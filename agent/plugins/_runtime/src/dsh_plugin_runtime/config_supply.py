"""受控结构化配置公共供给（maintenance 公共契约，2026-10-08 Ben 批准边界）。

平台注册 config_id 与安全存储绑定；插件拥有引擎结构、脱敏、校验、空 key/换序规则。
身份沿 require_principal 可信上下文校验；消费者由 broker 固定绑定，不从 payload 自授权。
管理替换与执行字段写均强制 revision，CAS 由存储原子操作跨实例覆盖。
"""
from __future__ import annotations

import fcntl
import hashlib
import json
from copy import deepcopy

from dsh_plugin_runtime.host import Principal, require_principal


class ConfigSupplyError(ValueError):
    pass


def _storage_read(storage, principal):
    """受控按身份读取：优先显式 read_for(principal)，否则沿用旧零参 get() 契约。"""
    read_for = getattr(storage, 'read_for', None)
    if callable(read_for):
        return read_for(principal)
    return storage.get()


def _real_principal(principal):
    """执行秘密/写权限只接受真实 Principal 实例，拒绝鸭子类型伪对象。"""
    if not isinstance(principal, Principal):
        raise PermissionError("trusted_principal_required")
    return principal


def _opaque_revision(value: dict) -> str:
    payload = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


class ConfigSupply:
    """平台侧受控配置供给；一个实例绑定一个 config_id。

    storage 契约：
      - get() -> dict（坏文件必须抛 ConfigSupplyError，不默吞空）
      - cas(expected_revision: str, new_value: dict) -> dict（原子 compare-and-swap，
        跨实例覆盖绑定同一持久存储的多实例并发；冲突抛 revision_conflict）
    """

    def __init__(self, config_id: str, *, storage, read_mask, validate, write_roles=frozenset({"platform:admin"}), run_fields=frozenset({"active"}), consumers=frozenset()):
        if not config_id or not isinstance(config_id, str):
            raise ConfigSupplyError("invalid_config_id")
        for name in ("get", "cas"):
            if not callable(getattr(storage, name, None)):
                raise ConfigSupplyError("invalid_storage")
        if not callable(read_mask) or not callable(validate):
            raise ConfigSupplyError("invalid_binding")
        self.config_id = config_id
        self._storage = storage
        self._read_mask = read_mask
        self._validate = validate
        self._write_roles = frozenset(write_roles)
        self._run_fields = frozenset(run_fields)
        self._consumers = frozenset(consumers)

    def read(self, principal) -> dict:
        """普通登录可读：脱敏结构 + opaque revision，不返回原始密钥/路径。"""
        principal = _real_principal(require_principal(principal))
        value = _storage_read(self._storage, principal)
        return {"config": self._read_mask(value), "revision": _opaque_revision(value), "configured": True}

    def replace(self, value: dict, expected_revision: str, principal) -> dict:
        """管理替换：真实管理身份 + 强制 revision CAS + 插件校验；返回新 revision。"""
        principal = _real_principal(require_principal(principal, self._write_roles))
        if not isinstance(value, dict):
            raise ConfigSupplyError("invalid_config_value")
        if not expected_revision or not isinstance(expected_revision, str):
            raise ConfigSupplyError("expected_revision_required")
        old = _storage_read(self._storage, principal)
        normalized = self._validate(value, old)
        stored = self._storage.cas(expected_revision, normalized)
        return {"revision": _opaque_revision(stored)}

    def execution_read(self, execution: dict) -> dict:
        """仅 broker 固定绑定的声明消费者取得快照；身份与 consumer 均来自可信执行上下文。"""
        if not isinstance(execution, dict):
            raise PermissionError("trusted_execution_required")
        principal = _real_principal(require_principal(execution.get("principal")))
        consumer = execution.get("consumer_id")
        if not isinstance(consumer, str) or consumer not in self._consumers:
            raise PermissionError("consumer_not_declared")
        value = _storage_read(self._storage, principal)
        return {"config": deepcopy(value), "revision": _opaque_revision(value)}

    def runtime_update(self, patch: dict, expected_revision: str, execution: dict) -> dict:
        """执行者仅更新声明运行字段（active），强制 revision + 类型/索引校验。"""
        if not isinstance(execution, dict):
            raise PermissionError("trusted_execution_required")
        principal = _real_principal(require_principal(execution.get("principal")))
        consumer = execution.get("consumer_id")
        if not isinstance(consumer, str) or consumer not in self._consumers:
            raise PermissionError("consumer_not_declared")
        if not isinstance(patch, dict) or not patch or not set(patch).issubset(self._run_fields):
            raise ConfigSupplyError("invalid_runtime_fields")
        if not expected_revision or not isinstance(expected_revision, str):
            raise ConfigSupplyError("expected_revision_required")
        old = _storage_read(self._storage, principal)
        updated = {**old}
        for key, new_value in patch.items():
            if key == "active":
                if not isinstance(new_value, int) or isinstance(new_value, bool) or new_value < 0:
                    raise ConfigSupplyError("invalid_active_value")
                engines = old.get("engines")
                if isinstance(engines, list) and new_value >= len(engines):
                    raise ConfigSupplyError("active_out_of_range")
                updated[key] = new_value
            else:
                # 未来运行字段按各自类型约束；本契约只声明 active
                raise ConfigSupplyError("invalid_runtime_fields")
        stored = self._storage.cas(expected_revision, updated)
        return {"revision": _opaque_revision(stored)}


class FileStorage:
    """生产配置存储：单文件 + 跨实例原子 CAS（fcntl.flock）。坏文件显式失败，不默吞空。"""

    def __init__(self, path):
        self.path = path

    def get(self) -> dict:
        if not self.path.exists():
            raise ConfigSupplyError("config_not_found")
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            raise ConfigSupplyError("invalid_stored_config") from exc
        if not isinstance(value, dict):
            raise ConfigSupplyError("invalid_stored_config")
        return value

    def cas(self, expected_revision: str, new_value: dict, *, budget=None) -> dict:
        # 先序列化（失败不触碰原文件），再用独立稳定锁文件 + os.replace 原子替换。
        serialized = json.dumps(new_value, ensure_ascii=False)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.path.with_suffix(self.path.suffix + ".lock")
        with open(lock_path, "a+") as lock_f:
            fcntl.flock(lock_f, fcntl.LOCK_EX)
            try:
                old = self.get()
                if _opaque_revision(old) != expected_revision:
                    raise ConfigSupplyError("revision_conflict")
                tmp = self.path.with_suffix(self.path.suffix + ".tmp")
                if budget is not None:budget.check()
                try:
                    tmp.write_text(serialized, encoding="utf-8")
                    import os as _os
                    if budget is not None:budget.check()
                    _os.replace(tmp, self.path)
                finally:
                    if tmp.exists():tmp.unlink()
                return deepcopy(new_value)
            finally:
                fcntl.flock(lock_f, fcntl.LOCK_UN)


class SecretConfigSupply(ConfigSupply):
    """Parent-only finite secret retention, with policy executed by its owner worker."""
    def __init__(self, config_id, *, storage, owner_plugin, declaration, consumers=frozenset()):
        import re
        if type(config_id) is not str or not config_id or type(owner_plugin) is not str or not owner_plugin:
            raise ConfigSupplyError('invalid_config_binding')
        if type(declaration) is not dict or set(declaration)!={'config_id','secret_slots','mask','retained_moves'} or declaration['config_id']!=config_id:
            raise ConfigSupplyError('invalid_config_binding')
        slots=declaration['secret_slots'];mask=declaration['mask'];moves=declaration['retained_moves']
        pattern=r'/(?:[A-Za-z_][A-Za-z0-9_]*|\*)(?:/(?:[A-Za-z_][A-Za-z0-9_]*|\*))*'
        if type(slots) is not list or not 1<=len(slots)<=16 or any(type(s) is not str or not re.fullmatch(pattern,s) or s.count('*')>1 for s in slots) or len(set(slots))!=len(slots):
            raise ConfigSupplyError('invalid_config_binding')
        if type(mask) is not dict or set(mask)!={'threshold','prefix','suffix','short','separator'} or any(type(mask[k]) is not int or not 0<=mask[k]<=64 for k in ('threshold','prefix','suffix')) or mask['threshold']<mask['prefix']+mask['suffix'] or any(type(mask[k]) is not str or len(mask[k])>32 for k in ('short','separator')):
            raise ConfigSupplyError('invalid_config_binding')
        if type(moves) is not list or len(moves)>16 or any(type(m) is not dict or set(m)!={'from','to'} or not self._allowed(m['from'],slots) or not self._allowed(m['to'],slots) or '*' in m['from']+m['to'] for m in moves):
            raise ConfigSupplyError('invalid_config_binding')
        if not callable(getattr(storage,'get',None)) or not callable(getattr(storage,'cas',None)):
            raise ConfigSupplyError('invalid_storage')
        self.config_id=config_id;self.owner_plugin=owner_plugin;self._storage=storage
        self._secret_slots=tuple(slots);self._mask=deepcopy(mask);self._moves=tuple((m['from'],m['to']) for m in moves)
        self._consumers=frozenset(consumers);self._write_roles=frozenset({'platform:admin'});self._run_fields=frozenset({'active'})

    @staticmethod
    def _allowed(slot,patterns):
        import re
        if type(slot) is not str:return False
        for pattern in patterns:
            a=slot.split('/')[1:];b=pattern.split('/')[1:]
            if len(a)==len(b) and all(x==y or y=='*' and re.fullmatch(r'0|[1-9][0-9]{0,3}',x) for x,y in zip(a,b)):return True
        return False

    @staticmethod
    def _location(value,slot):
        parts=slot.split('/')[1:];current=value
        for part in parts[:-1]:
            if isinstance(current,dict):current=current.get(part)
            elif isinstance(current,list) and part.isdecimal() and int(part)<len(current):current=current[int(part)]
            else:raise ConfigSupplyError('invalid_secret_target')
        if not isinstance(current,dict):raise ConfigSupplyError('invalid_secret_target')
        return current,parts[-1]

    def _owner(self,principal,source_plugin,write=False):
        _real_principal(require_principal(principal,self._write_roles if write else ()))
        if source_plugin!=self.owner_plugin:raise PermissionError('config_owner_required')

    def _prepare(self,principal,source_plugin,request_state,write):
        import secrets
        self._owner(principal,source_plugin,write)
        if type(request_state) is not dict:raise ConfigSupplyError('trusted_config_request_required')
        old=_storage_read(self._storage,principal)
        try:encoded=json.dumps(old,ensure_ascii=False,allow_nan=False).encode()
        except (ValueError,TypeError):raise ConfigSupplyError('invalid_stored_config') from None
        if len(encoded)>1024*1024:raise ConfigSupplyError('config_plan_too_large')
        value=deepcopy(old);revision=_opaque_revision(old);descriptors=[];found=[]
        def visit(current,parts,prefix):
            if not parts:return
            head,*tail=parts
            if head=='*':
                if isinstance(current,list):
                    for i,item in enumerate(current):visit(item,tail,prefix+'/'+str(i))
            elif isinstance(current,dict) and head in current:
                if tail:visit(current[head],tail,prefix+'/'+head)
                else:
                    secret=current.pop(head)
                    if type(secret) is not str:raise ConfigSupplyError('invalid_stored_config')
                    found.append((prefix+'/'+head,secret))
        for pattern in self._secret_slots:visit(value,pattern.split('/')[1:],'')
        if len(found)>128:raise ConfigSupplyError('config_reference_limit')
        state=request_state.setdefault('_config_secret_refs',{'supplies':set(),'refs':{}})
        if len(state['supplies']|{self.config_id})>16 or len(state['refs'])+sum(bool(secret) for _,secret in found)>128:raise ConfigSupplyError('config_reference_limit')
        state['supplies'].add(self.config_id)
        for slot,secret in found:
            mask=self._mask
            masked=(secret[:mask['prefix']]+mask['separator']+(secret[-mask['suffix']:] if mask['suffix'] else '')) if len(secret)>mask['threshold'] else (mask['short'] if secret else '')
            descriptor={'slot':slot,'present':bool(secret),'masked':masked}
            if write and secret:
                ref=secrets.token_urlsafe(32)
                state['refs'][ref]=(self,revision,principal,source_plugin,slot,secret)
                descriptor['ref']=ref
            descriptors.append(descriptor)
        return {'value':value,'secrets':descriptors,'revision':revision,'configured':True}

    def prepare_read(self,principal,*,request_state,source_plugin):
        return self._prepare(principal,source_plugin,request_state,False)

    def prepare_replace(self,principal,*,request_state,source_plugin):
        return self._prepare(principal,source_plugin,request_state,True)

    def commit_replace(self,plan,principal,*,request_state,source_plugin,budget=None):
        self._owner(principal,source_plugin,True)
        if type(plan) is not dict or set(plan)!={'expected_revision','value','retained_secrets'} or type(plan['value']) is not dict or type(plan['retained_secrets']) is not list or len(plan['retained_secrets'])>128:
            raise ConfigSupplyError('invalid_config_plan')
        revision=plan['expected_revision']
        if type(revision) is not str or not revision:raise ConfigSupplyError('expected_revision_required')
        try:encoded=json.dumps(plan,ensure_ascii=False,allow_nan=False).encode()
        except (ValueError,TypeError):raise ConfigSupplyError('invalid_config_plan') from None
        if len(encoded)>1024*1024:raise ConfigSupplyError('config_plan_too_large')
        state=request_state.get('_config_secret_refs',{}) if type(request_state) is dict else {}
        refs=state.get('refs',{});used=set();targets=set();value=deepcopy(plan['value'])
        for item in plan['retained_secrets']:
            if type(item) is not dict or set(item)!={'ref','target_slot'} or type(item['ref']) is not str or type(item['target_slot']) is not str:raise ConfigSupplyError('invalid_secret_reference')
            ref=item['ref'];target=item['target_slot'];binding=refs.get(ref)
            if ref in used or target in targets or binding is None:raise ConfigSupplyError('invalid_secret_reference')
            supply,rev,actor,source,slot,secret=binding
            if supply is not self or actor is not principal or source!=source_plugin:raise ConfigSupplyError('invalid_secret_reference')
            if rev!=revision:raise ConfigSupplyError('revision_conflict')
            if not self._allowed(target,self._secret_slots) or target!=slot and (slot,target) not in self._moves:raise ConfigSupplyError('invalid_secret_target')
            parent,key=self._location(value,target)
            if parent.get(key) not in (None,''):raise ConfigSupplyError('secret_reference_conflict')
            parent[key]=secret;used.add(ref);targets.add(target)
        if budget is not None:budget.check()
        stored=self._storage.cas(revision,value,budget=budget)
        for ref in used:refs.pop(ref,None)
        return {'revision':_opaque_revision(stored)}

    def read(self,principal):raise ConfigSupplyError('config_plan_required')
    def replace(self,value,expected_revision,principal):raise ConfigSupplyError('config_plan_required')
