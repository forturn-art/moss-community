"""Standalone, account-owned model connections and bounded text calls."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import tempfile
from threading import BoundedSemaphore
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Body, Depends, HTTPException
from fastapi.responses import JSONResponse

from dsh_plugin_runtime.public_http import PublicHTTPError, resolve_public_https_address

ROOT = '/api/v1/platform-models'
UNTESTED = {'state': 'untested', 'reported_model': None}
PROBE_STATES = frozenset(('connected','timeout','invalid_credential','rate_limited',
    'model_unavailable','invalid_response','invalid_endpoint','provider_failed','unavailable'))
TEXT_STATES = (PROBE_STATES - {'connected'}) | {'completed','incomplete_output'}
MODEL = re.compile(r'[A-Za-z0-9._:/-]{1,160}')
KEY = re.compile(r'[\x21-\x7e]{12,512}')
CONNECTION_ID = re.compile(r'[0-9a-f]{32}')
DB_SCHEMA = """CREATE TABLE IF NOT EXISTS model_connection (
    id TEXT PRIMARY KEY, tenant TEXT NOT NULL, account TEXT NOT NULL, name TEXT NOT NULL,
    api_base TEXT NOT NULL, model TEXT NOT NULL, ciphertext TEXT NOT NULL,
    revision INTEGER NOT NULL, is_default INTEGER NOT NULL, probe TEXT NOT NULL,
    created_at TEXT NOT NULL
)"""


def private_bytes(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as handle:
        mode = os.fstat(handle.fileno()).st_mode
        if not stat.S_ISREG(mode) or mode & 0o077:
            raise ValueError('private_model_file_invalid')
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ValueError('private_model_file_too_large')
    return data


def _valid_base(value):
    if not isinstance(value,str) or not re.fullmatch(r'https://[a-z0-9.-]+(?:/[A-Za-z0-9._/-]*)?',value):
        return False
    url = urlsplit(value)
    return ('.' in (url.hostname or '') and not url.hostname.endswith('.')
            and not any(part in {'.','..'} for part in url.path.split('/'))
            and not url.path.endswith('/'))


def approved_providers(instance):
    try:
        body = json.loads(private_bytes(instance/'fde-model-providers.json',16384))
    except FileNotFoundError:
        return []
    if (not isinstance(body,dict) or set(body)!={'schema','providers'} or body['schema']!=1
            or not isinstance(body['providers'],list) or len(body['providers'])>20):
        raise ValueError('model_provider_manifest_invalid')
    seen = set()
    for row in body['providers']:
        if (not isinstance(row,dict) or set(row)!={'name','api_base'}
                or not isinstance(row['name'],str) or not 1<=len(row['name'].strip())<=80
                or not _valid_base(row['api_base']) or row['api_base'] in seen):
            raise ValueError('model_provider_manifest_invalid')
        seen.add(row['api_base'])
    return body['providers']


def bridge_probe(*, base, model, key, script):
    try:
        address = resolve_public_https_address(base)
        node = shutil.which('node')
        if not node or not script.is_file():
            return {'state':'unavailable','reported_model':None}
        request = json.dumps(dict(base=base,model=model,key=key,address=address)).encode()
        child = subprocess.run([node,str(script)],input=request,capture_output=True,timeout=10,
                               env={'PATH':os.defpath},check=True)
        result = json.loads(child.stdout)
        state, reported = result['state'], result['reported_model']
        if state not in PROBE_STATES:
            raise ValueError('model_probe_result_invalid')
        if not isinstance(reported,str) or not MODEL.fullmatch(reported) or key in reported:
            reported = None
        return {'state':state,'reported_model':reported}
    except PublicHTTPError as error:
        state = 'timeout' if str(error)=='public_http_timeout' else 'invalid_endpoint'
    except subprocess.TimeoutExpired:
        state = 'timeout'
    except (OSError,ValueError,KeyError,TypeError,subprocess.CalledProcessError):
        state = 'provider_failed'
    return {'state':state,'reported_model':None}


def text_failure(state):
    return {'state':state,'reported_model':None,'output':'','usage':None}


def bridge_complete(*, base, model, key, messages, script, timeout_s, cancel_event):
    stop = monotonic() + timeout_s
    cancelled = lambda: cancel_event is not None and cancel_event.is_set()
    if cancelled():
        return text_failure('cancelled')
    try:
        address = resolve_public_https_address(base)
        node = shutil.which('node')
        if not node or not script.is_file():
            return text_failure('unavailable')
        if cancelled():
            return text_failure('cancelled')
        remaining = stop - monotonic()
        if remaining <= 0:
            return text_failure('timeout')
        body = json.dumps(dict(operation='complete',base=base,model=model,key=key,address=address,
                               messages=messages,timeout_ms=max(1,int(remaining*1000))),ensure_ascii=False).encode()
        with subprocess.Popen([node,str(script)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL,env={'PATH':os.defpath}) as child:
            try:
                data = body
                while True:
                    if cancelled():
                        return text_failure('cancelled')
                    remaining = stop - monotonic()
                    if remaining <= 0:
                        return text_failure('timeout')
                    try:
                        raw,_ = child.communicate(data,timeout=min(.1,remaining))
                        break
                    except subprocess.TimeoutExpired:
                        data = None
                if cancelled():
                    return text_failure('cancelled')
                if child.returncode or len(raw)>131072 or key.encode() in raw:
                    return text_failure('invalid_response')
                answer = json.loads(raw)
                if not isinstance(answer,dict) or answer.get('state') not in TEXT_STATES:
                    return text_failure('invalid_response')
                if answer['state']!='completed':
                    return text_failure(answer['state'])
                reported, output, usage = answer['reported_model'], answer['output'], answer['usage']
                if (not isinstance(output,str) or not output.strip() or len(output.encode())>32768 or key in output
                        or reported is not None and (not isinstance(reported,str) or not MODEL.fullmatch(reported) or key in reported)
                        or usage is not None and (not isinstance(usage,dict)
                            or set(usage)!={'input_tokens','output_tokens','total_tokens'}
                            or any(type(n) is not int or n<0 for n in usage.values())
                            or usage['input_tokens']+usage['output_tokens']!=usage['total_tokens'])):
                    return text_failure('invalid_response')
                return dict(state='completed',output=output,reported_model=reported,usage=usage)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.communicate()
    except PublicHTTPError as error:
        return text_failure('timeout' if str(error)=='public_http_timeout' else 'invalid_endpoint')
    except (OSError,ValueError,KeyError,TypeError):
        return text_failure('provider_failed')


class Connections:
    def __init__(self,instance,bridge):
        self.instance = instance
        self.path = instance/'model-connections.sqlite3'
        self.key = instance/'model-connections.key'
        self.bridge = bridge
        self.capacity = BoundedSemaphore(4)

    @contextmanager
    def db(self, *, write=False):
        if self.path.is_symlink():
            raise ValueError('model_storage_invalid')
        with closing(sqlite3.connect(self.path,timeout=3)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute(DB_SCHEMA)
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db

    def cipher(self, *, create=False):
        try:
            return Fernet(private_bytes(self.key,44))
        except FileNotFoundError:
            if not create:
                raise ValueError('model_key_unavailable') from None
        fd,tmp = tempfile.mkstemp(prefix='.fde-model-key-',dir=self.instance)
        try:
            with os.fdopen(fd,'wb') as handle:
                handle.write(Fernet.generate_key())
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(tmp,self.key)
            except FileExistsError:
                pass
            return Fernet(private_bytes(self.key,44))
        finally:
            Path(tmp).unlink(missing_ok=True)

    @staticmethod
    def row(db, subject, identifier, expected=None):
        if not CONNECTION_ID.fullmatch(identifier):
            raise HTTPException(404,'未找到本人的模型连接')
        row = db.execute('SELECT * FROM model_connection WHERE tenant=? AND account=? AND id=?',
                         (*subject,identifier)).fetchone()
        if not row:
            raise HTTPException(404,'未找到本人的模型连接')
        if expected is not None and row['revision']!=expected:
            raise HTTPException(409,'连接配置已变化，请刷新后重试')
        return row

    @staticmethod
    def view(row):
        return {**{k:row[k] for k in ('id','name','api_base','model','revision')},
            'default':bool(row['is_default']),'masked_key':'••••••••','probe':json.loads(row['probe'])}

    def list(self,subject):
        with self.db() as db:
            return [self.view(row) for row in db.execute(
                'SELECT * FROM model_connection WHERE tenant=? AND account=? ORDER BY is_default DESC,created_at,id',subject)]

    def managed_list(self,tenant):
        """Masked management projection; never change execution ownership."""
        with self.db() as db:
            return [{**self.view(row),'owner_account_id':row['account']} for row in db.execute(
                'SELECT * FROM model_connection WHERE tenant=? ORDER BY created_at,id',(tenant,))]

    def managed_owner(self,tenant,identifier):
        if not CONNECTION_ID.fullmatch(identifier):
            raise HTTPException(404,'未找到模型连接')
        with self.db() as db:
            row=db.execute('SELECT account FROM model_connection WHERE tenant=? AND id=?',
                           (tenant,identifier)).fetchone()
            if not row:
                raise HTTPException(404,'未找到模型连接')
            return tenant,row['account']

    def save(self,subject,body,identifier=None):
        expected = revision(body,required=identifier is not None)
        data = draft(body,expected=identifier is not None,require_key=identifier is None)
        self.assert_approved(data['api_base'])
        name,base,model,key = (data[k] for k in ('name','api_base','model','api_key'))
        empty = json.dumps(UNTESTED)
        with self.db(write=True) as db:
            if identifier is None:
                count = db.execute('SELECT count(*) FROM model_connection WHERE tenant=? AND account=?',subject).fetchone()[0]
                if count>=8:
                    raise HTTPException(422,'每个开发者最多保留 8 个模型连接')
                cipher = self.cipher(create=db.execute('SELECT 1 FROM model_connection LIMIT 1').fetchone() is None)
                identifier = uuid4().hex
                db.execute('INSERT INTO model_connection VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                    (identifier,*subject,name,base,model,cipher.encrypt(key.encode()).decode(),1,0,empty,now()))
            else:
                old = self.row(db,subject,identifier,expected)
                if base!=old['api_base'] and key is None:
                    raise HTTPException(422,'更换供应方地址时，请重新填写该供应方的密钥')
                ciphertext = old['ciphertext'] if key is None else self.cipher().encrypt(key.encode()).decode()
                unchanged = (base,model,ciphertext)==(old['api_base'],old['model'],old['ciphertext'])
                db.execute('UPDATE model_connection SET name=?,api_base=?,model=?,ciphertext=?,revision=?,probe=? WHERE id=?',
                    (name,base,model,ciphertext,expected+1,old['probe'] if unchanged else empty,identifier))
            return self.view(self.row(db,subject,identifier))

    def change(self,subject,identifier,expected,action):
        with self.db(write=True) as db:
            row = self.row(db,subject,identifier,expected)
            if action=='revoke':
                db.execute('DELETE FROM model_connection WHERE id=?',(identifier,))
                return {'revoked':True}
            if json.loads(row['probe'])['state']!='connected':
                raise HTTPException(409,'先测试当前配置，再设为默认连接')
            self.assert_approved(row['api_base'])
            db.execute('UPDATE model_connection SET is_default=(id=?) WHERE tenant=? AND account=?',
                       (identifier,*subject))
            return self.view(self.row(db,subject,identifier))

    def assert_approved(self,base):
        if base not in {row['api_base'] for row in approved_providers(self.instance)}:
            raise HTTPException(422,'该服务地址尚未获独立平台批准')

    def perform(self,base,model,key):
        self.assert_approved(base)
        if not self.capacity.acquire(blocking=False):
            raise HTTPException(429,'当前模型测试较多，请稍后再试')
        try:
            return {**bridge_probe(base=base,model=model,key=key,script=self.bridge),'tested_at':now()}
        finally:
            self.capacity.release()

    def probe(self,subject,identifier,expected,still_active):
        with self.db() as db:
            row = self.row(db,subject,identifier,expected)
            base,model = row['api_base'],row['model']
            key = self.cipher().decrypt(row['ciphertext'].encode()).decode()
        still_active()
        result = self.perform(base,model,key)
        still_active()
        with self.db(write=True) as db:
            self.row(db,subject,identifier,expected)
            db.execute('UPDATE model_connection SET probe=? WHERE id=?',(json.dumps(result),identifier))
            return self.view(self.row(db,subject,identifier))

    def run_text(self,subject,identifier,expected,messages,*,timeout_s,cancel_event,still_active):
        """Consume one explicit tested revision under its current account."""
        if (type(identifier) is not str or type(expected) is not int
                or type(timeout_s) not in (int,float) or not math.isfinite(timeout_s) or timeout_s<=0
                or type(messages) is not list or not 1<=len(messages)<=40 or any(
                    type(m) is not dict or set(m)!={'role','content'} or m['role'] not in ('user','assistant')
                    or type(m['content']) is not str or not m['content'].strip()
                    for m in messages)):
            return text_failure('invalid_input')
        if len(json.dumps(messages,ensure_ascii=False).encode())>196608 or messages[-1]['role']!='user':
            return text_failure('invalid_input')
        if cancel_event is not None and cancel_event.is_set():
            return text_failure('cancelled')
        if not self.capacity.acquire(blocking=False):
            return text_failure('capacity')
        try:
            still_active()
            with self.db() as db:
                row = self.row(db,subject,identifier,expected)
                if json.loads(row['probe'])['state']!='connected':
                    return text_failure('connection_unverified')
                base, model = row['api_base'], row['model']
                descriptor = {key:row[key] for key in ('id','revision','model','name')}
                self.assert_approved(base)
                key = self.cipher().decrypt(row['ciphertext'].encode()).decode()
            answer = bridge_complete(base=base,model=model,key=key,messages=messages,script=self.bridge,
                timeout_s=min(90,timeout_s),cancel_event=cancel_event)
            still_active()
            with self.db() as db:
                self.row(db,subject,identifier,expected)
                self.assert_approved(base)
            return {**answer,'connection':descriptor}
        except (HTTPException,PermissionError):
            return text_failure('connection_unavailable')
        except (ValueError,OSError,sqlite3.Error,InvalidToken):
            return text_failure('unavailable')
        finally:
            self.capacity.release()


def now():
    return datetime.now(timezone.utc).isoformat()


def revision(body,*,required=True):
    value = body.get('expected_revision') if isinstance(body,dict) else None
    if required and (type(value) is not int or not 1<=value<2**31):
        raise HTTPException(422,'缺少有效的连接修订，请刷新后重试')
    return value


def draft(body,*,expected=False,require_key=True):
    keys = {'name','api_base','model','api_key'} | ({'expected_revision'} if expected else set())
    if not isinstance(body,dict) or set(body)-keys:
        raise HTTPException(422,'模型连接字段无效')
    name, base, model, key = (body.get(k) for k in ('name','api_base','model','api_key'))
    if (not isinstance(name,str) or not 1<=len(name.strip())<=80 or not _valid_base(base)
            or not isinstance(model,str) or not MODEL.fullmatch(model)
            or ((require_key or key is not None) and (not isinstance(key,str) or not KEY.fullmatch(key)))):
        raise HTTPException(422,'请核对名称、批准地址、模型 ID 和 API Key')
    return dict(name=name.strip(),api_base=base,model=model,api_key=key)


def mount_models(app,*,instance,bridge,identity,headers,store=None):
    from app.auth import ALL_PERMISSIONS
    from fde_model_ui import mount_models_ui
    store = store or Connections(instance,bridge)

    def actor(account=Depends(identity.get_current_account)):
        if 'task:manage' not in account.get('permissions',[]):
            raise HTTPException(403,'需要独立平台开发者权限')
        return account['tenant_id'],account['account_id']

    def active(subject):
        account = identity.account_context(subject[1])
        if not account or account['tenant_id']!=subject[0] or 'task:manage' not in account['permissions']:
            raise HTTPException(401,'开发者权限已失效')

    def administrator(subject):
        account=identity.account_context(subject[1])
        return bool(account and account['tenant_id']==subject[0]
                    and set(ALL_PERMISSIONS).issubset(account.get('permissions',())))

    def target(subject,identifier):
        return store.managed_owner(subject[0],identifier) if administrator(subject) else subject

    def active_target(subject,identifier,owner):
        active(subject)
        if target(subject,identifier)!=owner:
            raise HTTPException(403,'模型管理权限已变化，请刷新')

    def listing(subject):
        managed=administrator(subject)
        rows=store.managed_list(subject[0]) if managed else store.list(subject)
        for row in rows:
            owner_id=row.get('owner_account_id',subject[1])
            owner=identity.account_context(owner_id) or {}
            row['owner_name']=owner.get('username') or owner.get('name') or '已停用账号'
            row['owned']=owner_id==subject[1]
        return dict(providers=approved_providers(instance),connections=rows,management=managed)

    def safe(call,status=200):
        try:
            return JSONResponse(call(),status_code=status,headers=headers)
        except (ValueError,OSError,sqlite3.Error,InvalidToken):
            raise HTTPException(503,'模型连接暂不可用，普通工具可继续使用') from None

    @app.get(ROOT)
    def get_models(subject=Depends(actor)):
        return safe(lambda:listing(subject))

    @app.post(ROOT+'/connections')
    def add_connection(body: object=Body(...),subject=Depends(actor)):
        return safe(lambda:store.save(subject,body),201)

    @app.put(ROOT+'/connections/{identifier}')
    def update_connection(identifier: str,body: object=Body(...),subject=Depends(actor)):
        return safe(lambda:store.save(target(subject,identifier),body,identifier))

    @app.post(ROOT+'/probe')
    def probe_draft(body: object=Body(...),subject=Depends(actor)):
        data=draft(body)
        return safe(lambda:store.perform(data['api_base'],data['model'],data['api_key']))

    @app.post(ROOT+'/connections/{identifier}/{action}')
    def connection_action(identifier: str,action: str,body: object=Body(...),subject=Depends(actor)):
        if action not in {'probe','default','revoke'}:
            raise HTTPException(404,'未找到此连接操作')
        expected=revision(body)
        if set(body)!={'expected_revision'}:
            raise HTTPException(422,'操作字段无效')
        if action=='probe':
            def probe_saved():
                owner=target(subject,identifier)
                return store.probe(owner,identifier,expected,lambda:active_target(subject,identifier,owner))
            return safe(probe_saved)
        return safe(lambda:store.change(target(subject,identifier),identifier,expected,action))

    mount_models_ui(app,headers)
