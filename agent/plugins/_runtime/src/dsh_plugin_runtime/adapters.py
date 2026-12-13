"""资源/配置插件的通用 hosting 适配器（决定账 #50）。

资源插件 = plugins.base.ResourcePlugin 子类（__init__(config) + query/invoke 不带 principal）。
config_only 插件 = 只声明配置、不执行 query/invoke 的系统插件（kind=system + interface.mode=config_only）。

本模块把这两类插件统一包装成 hosting 契约（决定账 #48/#45 冻结）：
- start/close/health：资源/配置插件无后台线程，no-op / ready；
- principal(account)：从宿主 get_current_account 构造可信 Principal（唯一可信来源）；
- call(operation, payload, principal, config)：执行可信身份 + 权限求交校验，再按 request-scope 注入
  config 调用 inner 的 query/invoke，结果转 dict（可 JSON 序列化）。
"""
from __future__ import annotations

from dsh_plugin_sdk.identity import principal_from_account
from dsh_plugin_sdk.localization import normalize_message_metadata

import json
from dataclasses import dataclass, field

from .host import HostContext, HostError, Principal
from .client_context import TrustedClientContext


# ---------- 可信身份构造（唯一来源 = 宿主登录会话） ----------



def _coerce_principal(principal) -> Principal:
    if principal is None:
        raise PermissionError('untrusted_principal_required')
    if not isinstance(principal, Principal):
        raise PermissionError('trusted_principal_required')
    return principal


# ---------- 资源插件适配器 ----------

@dataclass
class HostedResourceAdapter:
    """把 ResourcePlugin 包装成 hosting 契约；config 按 request-scope 注入（带缓存），并执行 principal 校验。

    资源插件本身不自行鉴权（多租户/权限在宿主侧），但宿主侧必须在调用前完成
    账号/租户/权限求交——本适配器负责「可信身份 + required_permissions 求交」，
    租户数据过滤由主程序网关 get_current_account 的 tenant 归属保证。
    """
    context: HostContext
    _cache: dict = field(default_factory=dict)

    @property
    def plugin_id(self) -> str:
        return self.context.plugin_id

    @property
    def manifest(self):
        return self.context.manifest

    @property
    def required_permissions(self) -> frozenset[str]:
        return frozenset(self.manifest.required_permissions) if self.manifest else frozenset()

    @property
    def data_scope(self) -> tuple[str, ...]:
        return self.manifest.data_scope if self.manifest else ('account',)

    # ---- hosting 生命周期 ----

    def start(self):
        pass

    def close(self):
        self._cache.clear()

    def health(self):
        return {"state": "ready"}

    @staticmethod
    def principal(account):
        return principal_from_account(account)

    # ---- 运行调用（唯一入口） ----

    def call(self, operation, payload, principal, config=None, *, cancel_event=None):
        principal = self._authorize(principal, operation)
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("resource_invocation_cancelled")
        inner = self._instance(config)
        result = getattr(inner, operation)(payload)
        out = result.model_dump() if hasattr(result, 'model_dump') else result
        if operation in ('query', 'invoke'):
            out = normalize_message_metadata(out, self.context.plugin_id)
        if isinstance(out, dict):
            # 记录宿主侧求交结果，供审计/可观测（不覆盖插件自身 meta）
            out.setdefault('meta', {})
            if isinstance(out['meta'], dict):
                out['meta'].setdefault('scope', list(self.data_scope))
        return out

    def _authorize(self, principal, operation) -> Principal:
        principal = _coerce_principal(principal)
        missing = sorted(self.required_permissions - principal.permissions)
        if missing:
            raise PermissionError(f"forbidden: missing_permissions={missing}")
        return principal

    def _instance(self, config):
        """request-scope 实例：按 config 指纹缓存，避免每次重新加载重型索引。"""
        key = json.dumps(config, sort_keys=True, ensure_ascii=False, default=str) if config else ''
        inst = self._cache.get(key)
        if inst is None:
            cls = self._resource_class()
            inst = cls(config)
            self._cache[key] = inst
        return inst

    def instance(self, config=None):
        """公开 request-scope 实例入口（政策管线等需要 ResourcePlugin 方法时经 host 拿 adapter 再取实例）。"""
        return self._instance(config)

    def _resource_class(self):
        from plugins import REGISTRY, DISCOVERY_FAILURES
        if self.plugin_id in DISCOVERY_FAILURES:
            raise HostError(f"resource_discovery_failed: {DISCOVERY_FAILURES[self.plugin_id]}")
        cls = REGISTRY.get(self.plugin_id)
        if cls is None:
            raise HostError(f"resource_class_missing: {self.plugin_id}")
        return cls

    # ---- 可选能力（知识库类插件实现；透传给 request-scope 实例） ----

    @property
    def label(self) -> str:
        try:
            return self._resource_class().label or self.plugin_id
        except Exception:
            return self.plugin_id

    def stats(self, config=None) -> dict:
        fn = getattr(self._instance(config), 'stats', None)
        return fn() if callable(fn) else {}

    def categories(self, config=None) -> list[dict]:
        fn = getattr(self._instance(config), 'categories', None)
        return fn() if callable(fn) else []

    def document(self, doc_id: str, config=None):
        fn = getattr(self._instance(config), 'document', None)
        return fn(doc_id) if callable(fn) else None


def create_resource_adapter(context: HostContext):
    """资源插件通用 factory（hosting.entrypoint 统一指向此函数）。"""
    return HostedResourceAdapter(context)


# ---------- config_only 适配器 ----------

@dataclass
class ConfigOnlyAdapter:
    """config_only 插件（kind=system + interface.mode=config_only）适配器。

    只声明配置、无执行入口；query/invoke 一律拒绝（不伪装成可 query/invoke）。
    """
    context: HostContext

    def start(self):
        pass

    def close(self):
        pass

    def health(self):
        return {"state": "ready"}

    @staticmethod
    def principal(account):
        return principal_from_account(account)

    def query(self, payload, principal=None):
        return {"ok": False, "items": [], "total": 0, "error": "config_only_no_query"}

    def invoke(self, payload, principal=None):
        return {"ok": False, "result": {}, "error": "config_only_no_invoke"}


def create_config_only(context: HostContext):
    """config_only 插件通用 factory（hosting.entrypoint 统一指向此函数）。"""
    return ConfigOnlyAdapter(context)
