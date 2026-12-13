"""Plugin-facing values and injected interfaces, with no host implementation."""
from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from .identity import Principal

@dataclass(frozen=True)
class MonitoringConfig:
    """S4 监控四维：plugin.json monitoring 声明（可选）。"""
    enabled: bool = False
    sample_rate: float = 1.0


@dataclass(frozen=True)
class Manifest:
    plugin_id: str
    version: str
    plugin_dir: Path
    entrypoint: str
    python_path: Path
    dependencies: tuple[str, ...]
    default_enabled: bool
    host_instance_scope: str   # 'platform'（全局共享）| 'tenant'（按租户实例）——决定账 #45 冻结（旧 mount 改名）
    kind: str                  # 'retrieval' | 'action' | 'mixed' | 'system'——决定账 #45 冻结（旧 plugin/resource 废弃）
    interface_mode: str        # 'query' | 'invoke' | 'config_only'——config_only 插件只声明配置，无执行入口
    data_scope: tuple[str, ...]      # ['account','tenant','platform'] 子集，逐级包含
    singleton: bool                   # 每个实例键只允许一个实例
    version_policy: str               # 'single_active' | 'per_tenant_revision' | 'per_account_preference'
    required_permissions: tuple[str, ...]  # 插件声明的最小权限
    governance: dict                  # callable_by_session/standalone/show_to_user/has_front/has_admin/default_enabled
    metadata: dict
    monitoring: MonitoringConfig = MonitoringConfig()  # S4 监控四维


@dataclass(frozen=True)
class SQLResult:
    """SQL 网关返回（方案A′ §1.2 冻结）。"""
    ok: bool
    rows: list[dict] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    error_code: str = ""
    audit_id: str = ""
    masked: bool = False


class CredentialResolver(Protocol):
    """凭据解析器（方案A′ §3 冻结）：按需注入，绝不返回明文到浏览器或写入插件数据目录。"""

    def get(self, plugin_id: str, name: str, tenant_id: str) -> Any:
        """返回内存态解密凭据引用（Secret），或 None。"""
        ...


class SQLGateway(Protocol):
    """唯一 SQL 执行入口（方案A′ §1.2 冻结）：插件不得接收连接串/engine/driver/数据库凭据。"""

    def execute(self, principal: Principal, connection_id: str, statement: str,
                purpose: str, export_mode: bool = False) -> SQLResult:
        """唯一 SQL 执行入口。connection_id 必须来自连接注册表，不接受裸连接串。"""
        ...


@dataclass(frozen=True)
class HostContext:
    plugin_id: str
    plugin_dir: Path
    data_dir: Path
    dependencies: object
    services: object
    processes: object  # legacy opaque host injection; no process API is published
    # 决定账 #45 / 方案A′ §3 冻结的宿主注入面：manifest 元数据 + 可信 principal + 凭据 + SQL 网关
    manifest: 'Manifest | None' = None
    principal: 'Principal | None' = None
    credentials: 'CredentialResolver | None' = None
    sql_gateway: 'SQLGateway | None' = None
    # Trusted execution root; a path reference never grants file access.
    workspace_dir: Path | None = None
    artifact_root: Path | None = None

