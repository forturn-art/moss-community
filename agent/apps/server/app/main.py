"""数字员工系统 —— 后端服务入口（FastAPI）。

能力对象生命周期 REST 接口（MVP 十点闭环的最小切片）：
  定义 → 改动(待发布) → 发布(正式) → 回退 → 运行(运行线)
"""
from __future__ import annotations

import collections as _compat_collections
collections = _compat_collections
import hashlib as _compat_hashlib
hashlib = _compat_hashlib
import json as _compat_json
json = _compat_json
import os
import re
import shutil as _shutil
shutil = _shutil
import threading
import unicodedata as _compat_unicodedata
unicodedata = _compat_unicodedata
import time as _compat_time
time = _compat_time
from pathlib import Path
from .platform_paths import workspace_root

import fastapi as _fastapi
from fastapi import FastAPI
import fastapi as _compat_fastapi
Depends = _compat_fastapi.Depends
HTTPException = _compat_fastapi.HTTPException
Request = _compat_fastapi.Request
Body = _fastapi.Body
File = _fastapi.File
Header = _fastapi.Header
UploadFile = _fastapi.UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi import responses as _responses
import fastapi.responses as _compat_fastapi_responses
FileResponse = _compat_fastapi_responses.FileResponse
HTMLResponse = _compat_fastapi_responses.HTMLResponse
StreamingResponse = _compat_fastapi_responses.StreamingResponse
Response = _responses.Response
from fastapi.staticfiles import StaticFiles
import pydantic as _pydantic
import pydantic as _compat_pydantic
Field = _compat_pydantic.Field

# Compatibility exports used by existing integrations and old/new fixtures.
BaseModel = _pydantic.BaseModel
StrictBool = _pydantic.StrictBool

from .models import Capability, CapabilityInstance, CapabilityRunHistoryItem, Resource, ResourceQueryRecord, ResourceSpec, RunRecord, Task, TaskRunRecord, now_iso
from . import models as _compat_models
CapabilitySpec = _compat_models.CapabilitySpec
Conflict = _compat_models.Conflict
TaskSpec = _compat_models.TaskSpec
from .hosting import (
    call as hosting_call,
    call_capability as hosting_call_capability,
    config_only_specs,
    default_config_from_meta,
    effective_config,
    get_host as hosting_get_host,
    is_retired_plugin,
    plugin_assets,
    plugin_code_dir,
    plugin_ready,
    principal_from,
    resource_categories as hosting_categories,
    resource_document as hosting_document,
    resource_label as hosting_label,
    resource_method as hosting_method,
    resource_stats as hosting_stats,
)
from .attachments import expand as expand_attachments
from .derive import compute_conflicts, compute_metrics, spec_diff
from .memory_host import memory_summary
from .plugin_registry import discover_plugins, read_plugin_meta
from .runtime import get_host_model_service, DshRuntime, compose_task, format_conversation_context, parse_edit_intent, resolve_resources
from .store import AnnotationStore, AssetMountStore, AuditStore, CapabilityStore, ChatLogStore, ContextConfigStore, ConversationStore, CredentialStore, DbConnectionStore, DialoguePluginStore, FileStore, FORMAL, GoalStore, LLMUsageStore, PluginStore, ResourceStore, StorageControlStore, TaskStore, TenantStore, ToolStore
from . import store as _compat_store
PENDING = _compat_store.PENDING
from .memory_gateway import HostedMemoryStore as MemoryStore
from .auth import DATA_PERMISSION_CATALOG, IDENTITY_TEMPLATES, PERMISSION_CATALOG, account_context, check_permission, effective_account_permissions, get_current_account, issue_session, require_permission, resolve_account, revoke_session
from .version import __version__

from .api import request_models as _request_models

app = FastAPI(title="Moss Agent", version=__version__)

store = CapabilityStore()
from .configuration_policy import (resource_configuration_validator, tenant_configuration_validator,
    validate_projection_configuration, ConfigurationPolicyUnavailable)
def _bootstrap_resource_validation(resources, spec, original_plugin=None):
    # This original bootstrap already reads the shipped metadata before native
    # hosting exists. Use that same authority only until bootstrap completes.
    metadata = read_plugin_meta(spec.plugin)
    if metadata is None:
        raise ConfigurationPolicyUnavailable()
    validate_projection_configuration(metadata, spec.config)
resource_store = ResourceStore(configuration_validator=_bootstrap_resource_validation)
task_store = TaskStore()
audit_store = AuditStore()
file_store = FileStore()
conv_store = ConversationStore()
from .conversation_runs import RunJournal as _MaintenanceRunJournal
from .service_providers.maintenance_authority import MaintenanceConversationMetadata as _MaintenanceConversationMetadata
_maintenance_run_journal = _MaintenanceRunJournal(conv_store.db_path)
from .api.frontend_error_reports import ErrorOutbox, mount_frontend_errors, start_delivery

_frontend_error_outbox = ErrorOutbox(_compat_store.DATA_DIR / 'frontend-errors.sqlite3', __version__)
mount_frontend_errors(app, _frontend_error_outbox, get_current_account, _maintenance_run_journal.owns_failed_run)
_frontend_error_source = os.environ.get('DSH_FRONTEND_ERROR_SOURCE_FILE')
if _frontend_error_source:
    try:
        start_delivery(app, _frontend_error_outbox, _frontend_error_source)
    except (OSError, ValueError):
        import logging
        logging.getLogger(__name__).warning('frontend_error_delivery_disabled_invalid_config')
app.state.maintenance_conversation_reader = _MaintenanceConversationMetadata(
    list_owned=lambda actor: conv_store.list_all(tenant=actor['tenant_id'], owner_account_id=actor['account_id']),
    account_busy=_maintenance_run_journal.account_busy,
)
from .conversation_shares import ConversationShareStore
conversation_share_store = ConversationShareStore(conv_store.db_path)
from .auth_recovery import AuthRecoveryStore
auth_recovery_store = AuthRecoveryStore(conv_store.db_path)
chat_log_store = ChatLogStore()
annotation_store = AnnotationStore()
dialogue_store = DialoguePluginStore()
llm_usage_store = LLMUsageStore()
tenant_store = TenantStore()
goal_store = GoalStore()
storage_control_store = StorageControlStore()
from .memory_learning import read_rule_defaults
context_config_store = ContextConfigStore()

from .services import audit_support as audit_support_api

_audit_support_handlers = audit_support_api.create_handlers(
    _call__client_ip=lambda *args, **kwargs: _client_ip(*args, **kwargs),
    get_audit_store=lambda: audit_store,
)

_client_ip = _audit_support_handlers['_client_ip']


_audit_record = _audit_support_handlers['_audit_record']
credential_store = CredentialStore()
asset_mount_store = AssetMountStore()
tool_store = ToolStore()
plugin_store = PluginStore()
db_connection_store = DbConnectionStore()
memory_store = MemoryStore()
_MEMORY_SWITCHES = ("memory_enabled", "memory_auto_capture", "memory_tool_capture")
runtime = DshRuntime()
# Installed only by the trusted native composition root; no legacy fallback.
native_memory_capture = None
native_memory_background = None


def set_native_memory_capture(capture):
    """Trusted composition seam; never register the capture object as a plugin service."""
    if capture is not None and not all(callable(getattr(capture, name, None)) for name in ('begin', 'complete')):
        raise ValueError('native_memory_capture_contract_required')
    global native_memory_capture
    native_memory_capture = capture


def set_native_memory_background(background):
    if background is not None and not all(callable(getattr(background, name, None))
            for name in ('tick', 'cancel_account', 'close', 'authorize')):
        raise ValueError('native_memory_background_contract_required')
    global native_memory_background
    native_memory_background = background


def _native_memory_tick():
    background = native_memory_background
    if background is not None:
        background.tick()


# 多租户种子数据（首次运行）：租户 / 组织 / 账号（权限直接挂账号，按身份模板赋值；能力经组织分配，决定账 #52）
# 系统插件 = 全局默认全部生效：首次启动自动登记 + 发布 + 挂载 both（对话+任务）。
# file/database/local 是平台内置底层能力，不依赖用户手动登记/发布/挂载（Ben 2026-09-16）。
from .services import bootstrap_support as bootstrap_support_api

_bootstrap_support_handlers = bootstrap_support_api.create_handlers(
    get_identity_templates=lambda: IDENTITY_TEMPLATES,
    original_file=__file__,
    get_credential_store=lambda: credential_store,
    default_config_from_meta=lambda *args, **kwargs: default_config_from_meta(*args, **kwargs),
    read_plugin_meta=lambda *args, **kwargs: read_plugin_meta(*args, **kwargs),
    get_resource_store=lambda: resource_store,
    get_store=lambda: store,
    get_tenant_store=lambda: tenant_store,
    get_tool_store=lambda: tool_store,
)

_ensure_system_plugins = _bootstrap_support_handlers['_ensure_system_plugins']


_ensure_system_plugins()
# All subsequent configuration writes use current in-memory loaded declarations.
resource_store.configuration_validator = resource_configuration_validator()


# 工具型能力注册（决定账 #29，幂等）：异地就医、自动化任务注册为能力，进前后台能力管理
_ensure_tool_capabilities = _bootstrap_support_handlers['_ensure_tool_capabilities']


_ensure_tool_capabilities()

# 权限系统迁移（决定账 #17，幂等）：旧权限串 → 新目录；种子账号归身份模板 + 补密码
_migrate_auth = _bootstrap_support_handlers['_migrate_auth']


_migrate_passwords = _bootstrap_support_handlers['_migrate_passwords']




_migrate_auth()
_migrate_passwords()
# 决定账 #55 复验反例⑤：旧空 owner 文件/目录转「租户内共享」（幂等，不盲目归账号）
file_store.migrate_orphan_ownership()
# 决定账 #59：现有账号直挂 permissions 迁为账号级附加例外（幂等，不丢权限）
tenant_store.migrate_permission_exceptions()


# ---------- 认证与权限（决定账 #17） ----------
LoginRequest = _request_models.LoginRequest


import sqlite3
from dsh_plugin_runtime.host import HostError as _AuditHostError
from .security_audit import register_platform_source
from .auth import AuthProvider, security_audit_for_account_resolver
from threading import Lock as _SecurityAuditLock

_security_audit_instance = None
_security_audit_lock = _SecurityAuditLock()

def _get_security_audit():
    global _security_audit_instance
    target = tenant_store.db_path.resolve()
    if _security_audit_instance is None or _security_audit_instance.source_path != target:
        with _security_audit_lock:
            if _security_audit_instance is None or _security_audit_instance.source_path != target:
                _security_audit_instance = security_audit_for_account_resolver(
                    AuthProvider(tenant_store).account_context)
    return _security_audit_instance

def _deliver_security_audit(source=None):
    try:
        return _get_security_audit().drain_outbox(
            tenant_store.db_path if source is None else source, limit=20)
    except (ValueError, PermissionError, OSError, sqlite3.Error, _AuditHostError):
        # Source business and fact are already committed; recovery owns retry.
        return {'recorded': 0, 'pending': 1}

def _ready_security_audit():
    service = _get_security_audit()
    try:
        service.ready()
    except (ValueError, PermissionError) as exc:
        import logging
        logging.getLogger(__name__).exception('Login audit receiver readiness failed')
        raise OSError('audit_receiver_unavailable') from exc
    return service

def _issue_security_audited_session(*args, **kwargs):
    # Session creation and its fact share the identity transaction; delivery is background work.
    return AuthProvider(tenant_store).issue_audited_session(*args, **kwargs)

# Only platform-owned transaction sources are registered at composition time.
register_platform_source(tenant_store.db_path, store.db_path)
register_platform_source(tenant_store.db_path, resource_store.db_path)

from .api import auth_endpoints as auth_endpoints_api
from .api import navigation as navigation_api

def _tenant_default_remember_days(account):
    """Resolve the tenant default only through the platform navigation contract."""
    effective = navigation_api.effective_menu_config(
        account, get_host=hosting_get_host, principal_from=principal_from,
    )
    if isinstance(effective, dict) and isinstance(effective.get("result"), dict):
        effective = effective["result"]
    config = effective.get("config") if isinstance(effective, dict) and isinstance(effective.get("config"), dict) else effective
    value = config.get("rememberDays") if isinstance(config, dict) else None
    if type(value) is not int:
        raise RuntimeError("invalid_menu_policy")
    return value

def _login_verification_available():
    """Enable the shared password rule only with a capable, server-selected login page."""
    try:
        manifest = _compat_json.loads(_WEB_SELECTION.current().read('build-manifest.json'))
    except (OSError, ValueError):
        raise HTTPException(503, '登录页面暂不可用，请稍后重试。') from None
    if not isinstance(manifest, dict) or manifest.get('schemaVersion') != 1:
        raise HTTPException(503, '登录页面暂不可用，请稍后重试。')
    return manifest.get('loginVerification') == 1


_auth_endpoints_handlers = auth_endpoints_api.create_handlers(
    get_data_permission_catalog=lambda: DATA_PERMISSION_CATALOG,
    get_identity_templates=lambda: IDENTITY_TEMPLATES,
    get_permission_catalog=lambda: PERMISSION_CATALOG,

    get_current_account=get_current_account,
    issue_session=lambda *args, **kwargs: issue_session(*args, **kwargs),
    require_permission=require_permission,
    revoke_session=lambda *args, **kwargs: revoke_session(*args, **kwargs),
    get_tenant_store=lambda: tenant_store,
    resolve_remember_days=_tenant_default_remember_days,
    resolve_account_context=account_context,
    issue_audited_session=_issue_security_audited_session,
    revoke_audited_session=lambda token: AuthProvider(tenant_store).revoke_audited_session(token),
    record_login_failure=lambda reason: tenant_store.record_failed_login(reason),
    login_verification_available=_login_verification_available,
)

login = _auth_endpoints_handlers['login']
app.post("/api/v1/auth/login")(login)

entry_policy = _auth_endpoints_handlers['entry_policy']
app.get("/api/v1/auth/entry-policy")(entry_policy)


me = _auth_endpoints_handlers['me']
app.get("/api/v1/auth/me")(me)


ChangePasswordRequest = _request_models.ChangePasswordRequest


change_password = _auth_endpoints_handlers['change_password']
app.post("/api/v1/auth/change-password")(change_password)


ProfileRequest = _request_models.ProfileRequest


update_profile = _auth_endpoints_handlers['update_profile']
app.patch("/api/v1/me/profile")(update_profile)


# Generic own-account preference; the optional language policy provider is separate.
from functools import lru_cache as _locale_lru_cache
from .api import localization as _localization_api
from .localepreferencestore import LocalePreferenceStore as _LocalePreferenceStore


@_locale_lru_cache(maxsize=1)
def _locale_preference_store():
    return _LocalePreferenceStore(_compat_store.DATA_DIR / "locale_preferences.db")


_locale_handlers = _localization_api.create_handlers(
    get_store=_locale_preference_store,
    get_current_account=get_current_account,
)
app.get("/api/v1/me/locale")(_locale_handlers["get_locale"])
app.patch("/api/v1/me/locale")(_locale_handlers["put_locale"])

from .api.development_source_presentation import create_handler as _create_source_presentation_handler
app.post("/api/v1/development-sources/presentation")(_create_source_presentation_handler(
    get_current_account=get_current_account, principal_from=principal_from,
    get_service=lambda: hosting_get_host().services.get("development_sources"),
))

from .localization_context import LocaleContextService as _LocaleContextService


def _locale_context_service():
    # Same authorities for HTTP and run creation; no second policy cache.
    return _LocaleContextService(get_host=hosting_get_host, resources=resource_store,
        tenant_settings_store=_plugin_settings_store,
        get_preference_store=_locale_preference_store)


def _public_locale_context(account):
    return _locale_context_service().get(account)


def freeze_locale_context(account):
    return _locale_context_service().freeze(account)


def _freeze_call_locale(account):
    from .conversation_locale import freeze_conversation_locale
    return freeze_conversation_locale(freeze_locale_context,account)


app.get("/api/v1/localization/context")(_localization_api.create_context_handler(
    get_context=_public_locale_context, get_current_account=get_current_account))



logout = _auth_endpoints_handlers['logout']
app.post("/api/v1/auth/logout")(logout)


list_permissions = _auth_endpoints_handlers['list_permissions']
app.get("/api/v1/auth/permissions")(list_permissions)

navigation_api.register_routes(
    app,
    get_current_account=get_current_account,
    get_host=hosting_get_host,
    principal_from=principal_from,
)


# 岗位卡（role）已删除（决定账 #52）：能力改由「组织 = 用户组」分配，账号经 org 自动继承。

# 资料库 = 真实个人文件（无占位种子；文件来自真实上传，磁盘 {id}_{name} 与库记录一一对应）

# maintenance：数据库查询统一为database；不再初始化旧smart-query资产或秘密。

from .services.web_assets import PublicStaticAssetCompression
app.add_middleware(PublicStaticAssetCompression)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


DefineRequest = _request_models.DefineRequest


UpdateRequest = _request_models.UpdateRequest


RunRequest = _request_models.RunRequest


_WORKSPACE_ROOT = workspace_root()  # apps/server/app → 工作区根
from .services.application_shell import resolve_web_dist
_WEB_DIST = resolve_web_dist(_WORKSPACE_ROOT, os.environ)
from .services.web_selection import WebSelection
# Only fixed-platform startup composes the trusted installation reader.
# Source development serves its configured build through the same asset routes.
_WEB_SELECTION = WebSelection(get_legacy_dist=lambda: _WEB_DIST,
    get_runtime=(lambda: getattr(app.state, 'plugin_runtime', None))
    if os.environ.get('DSH_PLATFORM_SOURCE_ROOT') is not None else None)


from .services import application_shell as application_shell_api

_application_shell_handlers = application_shell_api.create_handlers(
    get_WEB_DIST=lambda: _WEB_DIST,
    get_version=lambda: __version__,
    get_WEB_SELECTION=lambda: _WEB_SELECTION,
)

root = _application_shell_handlers['root']
app.get("/", include_in_schema=False)(root)
web_build_manifest = _application_shell_handlers['web_build_manifest']
app.get("/build-manifest.json", include_in_schema=False)(web_build_manifest)


# 产品前端静态资源（生产构建产物）：/assets/* 与 /brand/*（品牌图 robot-mask.png 等）
from .services.web_assets import create_selected_assets
app.mount("/assets", create_selected_assets(_WEB_SELECTION, prefix="assets"), name="web-assets")
app.mount("/shared-file-preview", create_selected_assets(_WEB_SELECTION, prefix="shared-file-preview"), name="shared-file-preview")
app.mount("/brand", create_selected_assets(_WEB_SELECTION, prefix="brand"), name="web-brand")
app.mount("/web-builds", create_selected_assets(_WEB_SELECTION), name="web-builds")


web_logo = _application_shell_handlers['web_logo']
app.get("/logo.png", include_in_schema=False)(web_logo)


# 静态服务工作区 docs/（面板的文档链接）
app.mount("/docs-md", StaticFiles(directory=str(_WORKSPACE_ROOT / "docs")), name="docs-md")


health = _application_shell_handlers['health']
app.get("/api/health")(health)


# ---------- 能力对象 ----------

from .api.capability_admin import create_handlers as _create_capability_admin_handlers
from .api import capability_admin as _capability_admin_models
CapabilityCategoryRequest = _capability_admin_models.CapabilityCategoryRequest
CapabilityTagsRequest = _capability_admin_models.CapabilityTagsRequest
CapabilityIconRequest = _capability_admin_models.CapabilityIconRequest
CapabilityRenameRequest = _capability_admin_models.CapabilityRenameRequest
CapabilityArchiveRequest = _capability_admin_models.CapabilityArchiveRequest
CapabilityMountRequest = _capability_admin_models.CapabilityMountRequest
CapabilityExpiryRequest = _capability_admin_models.CapabilityExpiryRequest
CapabilityStatusRequest = _capability_admin_models.CapabilityStatusRequest
CapabilityReorderRequest = _capability_admin_models.CapabilityReorderRequest
_capability_admin_handlers = _create_capability_admin_handlers(
    get_store=lambda: store,
    get_formal=lambda: FORMAL,
    require_permission=require_permission,
    _audit_record=lambda *a, **kw: _audit_record(*a, **kw),
    DefineRequest=DefineRequest,
    UpdateRequest=UpdateRequest,
    resolve_account_context=lambda aid: account_context(aid),
)

define_capability = _capability_admin_handlers['define_capability']
app.post("/api/v1/capabilities", response_model=Capability, status_code=201)(define_capability)


list_capabilities = _capability_admin_handlers['list_capabilities']
app.get("/api/v1/capabilities", response_model=list[Capability])(list_capabilities)


get_capability = _capability_admin_handlers['get_capability']
app.get("/api/v1/capabilities/{cap_id}", response_model=Capability)(get_capability)


update_capability = _capability_admin_handlers['update_capability']
app.put("/api/v1/capabilities/{cap_id}", response_model=Capability)(update_capability)


publish_capability = _capability_admin_handlers['publish_capability']
app.post("/api/v1/capabilities/{cap_id}/publish", response_model=Capability)(publish_capability)


rollback_capability = _capability_admin_handlers['rollback_capability']
app.post("/api/v1/capabilities/{cap_id}/rollback", response_model=Capability)(rollback_capability)


reject_capability = _capability_admin_handlers['reject_capability']
app.post("/api/v1/capabilities/{cap_id}/reject", response_model=Capability)(reject_capability)


from .services import capability_execution as capability_execution_api

_capability_execution_handlers = capability_execution_api.create_handlers(
    _data_answer=lambda *args, **kwargs: _data_answer(*args, **kwargs),
    _call__extract_output_values=lambda *args, **kwargs: _extract_output_values(*args, **kwargs),
    _is_incomplete=lambda *args, **kwargs: _is_incomplete(*args, **kwargs),
    _is_missing_query=lambda *args, **kwargs: _is_missing_query(*args, **kwargs),
    _ndjson=lambda *args, **kwargs: _ndjson(*args, **kwargs),
    _parse_data_sql_block=lambda *args, **kwargs: _parse_data_sql_block(*args, **kwargs),
    _run_data_sql=lambda *args, **kwargs: _run_data_sql(*args, **kwargs),
    _call__spec_outputs=lambda *args, **kwargs: _spec_outputs(*args, **kwargs),
    _style_instruction=lambda *args, **kwargs: _style_instruction(*args, **kwargs),
    get_audit_store=lambda: audit_store,
    get_chat_log_store=lambda: chat_log_store,
    compose_task=lambda *args, **kwargs: compose_task(*args, **kwargs),
    get_conv_store=lambda: conv_store,
    # 数据查询二次解读已退役（data_dialogue._data_answer 固定返回失败且不读
    # schema_context）：此处只保留契约所需的空值，避免引用未定义名称。
    get_data_catalog=lambda: "",
    get_dialogue_store=lambda: dialogue_store,
    effective_config=lambda *args, **kwargs: effective_config(*args, **kwargs),
    get_current_account=get_current_account,
    hosting_call_capability=lambda *args, **kwargs: hosting_call_capability(*args, **kwargs),
    principal_from=lambda *args, **kwargs: principal_from(*args, **kwargs),
    resolve_resources=lambda *args, **kwargs: resolve_resources(*args, **kwargs),
    get_resource_store=lambda: resource_store,
    get_runtime=lambda: runtime,
    get_store=lambda: store,
)

_spec_outputs = _capability_execution_handlers['_spec_outputs']


_extract_output_values = _capability_execution_handlers['_extract_output_values']












_run_capability = _capability_execution_handlers['_run_capability']


_TaskCancelled = _request_models._TaskCancelled


run_capability = _capability_execution_handlers['run_capability']
app.post("/api/v1/capabilities/{cap_id}/run", response_model=RunRecord)(run_capability)


list_runs = _capability_execution_handlers['list_runs']
app.get("/api/v1/capabilities/{cap_id}/runs", response_model=list[CapabilityRunHistoryItem])(list_runs)


# ---------- 资源对象（插件式 · §5 / 设计哲学基线 §4） ----------


from .services import resource_execution as resource_execution_api
from .plugin_governance_network import resource_consumer_inventory

def _locale_call_preflight(plugin_id,operation,principal):
    from .conversation_locale import locale_call_authorized
    return locale_call_authorized(hosting_get_host(),plugin_id,operation,principal)


_resource_execution_handlers = resource_execution_api.create_handlers(
    locale_call_preflight=_locale_call_preflight,
    freeze_locale_context=_freeze_call_locale,
    get_RESOURCE_CONSUMERS=lambda: resource_consumer_inventory(hosting_get_host()),
    get_SENSITIVE_CONFIG_KEYS=lambda: _SENSITIVE_CONFIG_KEYS,
    _call__call_resource=lambda *args, **kwargs: _call_resource(*args, **kwargs),
    _is_sensitive_action=lambda *args, **kwargs: _is_sensitive_action(*args, **kwargs),
    _call__mask_config=lambda *args, **kwargs: _mask_config(*args, **kwargs),
    _call__resource_spec=lambda *args, **kwargs: _resource_spec(*args, **kwargs),
    check_permission=lambda *args, **kwargs: check_permission(*args, **kwargs),
    get_dialogue_store=lambda: dialogue_store,
    effective_config=lambda *args, **kwargs: effective_config(*args, **kwargs),
    get_current_account=get_current_account,
    hosting_call=lambda *args, **kwargs: hosting_call(*args, **kwargs),
    hosting_categories=lambda *args, **kwargs: hosting_categories(*args, **kwargs),
    hosting_document=lambda *args, **kwargs: hosting_document(*args, **kwargs),
    hosting_label=lambda *args, **kwargs: hosting_label(*args, **kwargs),
    hosting_method=lambda *args, **kwargs: hosting_method(*args, **kwargs),
    hosting_stats=lambda *args, **kwargs: hosting_stats(*args, **kwargs),
    principal_from=lambda *args, **kwargs: principal_from(*args, **kwargs),
    get_resource_store=lambda: resource_store,
    get_plugin_manifest=lambda plugin: hosting_get_host().get_manifest(plugin),
)

_resource_spec = _resource_execution_handlers['_resource_spec']


_call_resource = _resource_execution_handlers['_call_resource']


_system_principal = _resource_execution_handlers['_system_principal']


ResourceDefineRequest = _request_models.ResourceDefineRequest


ResourceQueryRequest = _request_models.ResourceQueryRequest


from .api.resource_admin import create_handlers as _create_resource_admin_handlers
from .api import resource_admin as _resource_admin_models
ResourceCategoryRequest = _resource_admin_models.ResourceCategoryRequest
ResourceTagsRequest = _resource_admin_models.ResourceTagsRequest
ResourceIconRequest = _resource_admin_models.ResourceIconRequest
ResourceRenameRequest = _resource_admin_models.ResourceRenameRequest
ResourceArchiveRequest = _resource_admin_models.ResourceArchiveRequest
ResourceMountRequest = _resource_admin_models.ResourceMountRequest
ResourceExpiryRequest = _resource_admin_models.ResourceExpiryRequest
ResourceStatusRequest = _resource_admin_models.ResourceStatusRequest
ResourceReorderRequest = _resource_admin_models.ResourceReorderRequest
_resource_admin_handlers = _create_resource_admin_handlers(
    get_store=lambda: store,
    get_formal=lambda: FORMAL,
    get_resource_store=lambda: resource_store,
    get_system_plugins=lambda: _SYSTEM_PLUGINS,
    require_permission=require_permission,
    _audit_record=lambda *a, **kw: _audit_record(*a, **kw),
    ResourceDefineRequest=ResourceDefineRequest,
    is_retired_plugin=lambda *a, **kw: is_retired_plugin(*a, **kw),
    _mask_resource=lambda *a, **kw: _mask_resource(*a, **kw),
    require_plugin_test_gate=lambda *a, **kw: _require_plugin_test_gate(*a, **kw),
    resolve_account_context=lambda aid: account_context(aid),
)

define_resource = _resource_admin_handlers['define_resource']
app.post("/api/v1/resources", response_model=Resource, status_code=201)(define_resource)


# 系统级插件（平台内置基础能力，如文件读写/数据库对接）：前台业务资源隐藏，后台系统管理保留
_SYSTEM_PLUGINS = {"file", "database"}

# 消费者列表由同源宿主声明投影；平台编排与真实调用单独展示，不维护手工插件关系表。

# 资源 spec.config 中的敏感字段名（决定账 #55 复验阻断1：AK/SK 等不得经接口返回）
_SENSITIVE_CONFIG_KEYS = ("secret", "password", "token", "appkey", "api_key", "access_key", "private_key")


_mask_config = _resource_execution_handlers['_mask_config']


_mask_resource = _resource_execution_handlers['_mask_resource']


resource_consumers = _resource_execution_handlers['resource_consumers']
app.get("/api/v1/resources/consumers")(resource_consumers)


list_resources = _resource_admin_handlers['list_resources']
app.get("/api/v1/resources", response_model=list[Resource])(list_resources)


get_resource = _resource_admin_handlers['get_resource']
app.get("/api/v1/resources/{res_id}", response_model=Resource)(get_resource)


update_resource = _resource_admin_handlers['update_resource']
app.put("/api/v1/resources/{res_id}", response_model=Resource)(update_resource)


publish_resource = _resource_admin_handlers['publish_resource']
app.post("/api/v1/resources/{res_id}/publish", response_model=Resource)(publish_resource)




set_resource_category = _resource_admin_handlers['set_resource_category']
app.patch("/api/v1/resources/{res_id}/category", response_model=Resource)(set_resource_category)






set_resource_tags = _resource_admin_handlers['set_resource_tags']
app.patch("/api/v1/resources/{res_id}/tags", response_model=Resource)(set_resource_tags)


set_resource_icon = _resource_admin_handlers['set_resource_icon']
app.patch("/api/v1/resources/{res_id}/icon", response_model=Resource)(set_resource_icon)




rename_resource = _resource_admin_handlers['rename_resource']
app.patch("/api/v1/resources/{res_id}/name", response_model=Resource)(rename_resource)




archive_resource = _resource_admin_handlers['archive_resource']
app.post("/api/v1/resources/{res_id}/archive", response_model=Resource)(archive_resource)




set_resource_mount = _resource_admin_handlers['set_resource_mount']
app.patch("/api/v1/resources/{res_id}/mount", response_model=Resource)(set_resource_mount)




set_resource_expiry = _resource_admin_handlers['set_resource_expiry']
app.patch("/api/v1/resources/{res_id}/expiry", response_model=Resource)(set_resource_expiry)




set_resource_status = _resource_admin_handlers['set_resource_status']
app.patch("/api/v1/resources/{res_id}/status", response_model=Resource)(set_resource_status)




reorder_resources = _resource_admin_handlers['reorder_resources']
app.post("/api/v1/resources/reorder")(reorder_resources)


rollback_resource = _resource_admin_handlers['rollback_resource']
app.post("/api/v1/resources/{res_id}/rollback", response_model=Resource)(rollback_resource)


reject_resource = _resource_admin_handlers['reject_resource']
app.post("/api/v1/resources/{res_id}/reject", response_model=Resource)(reject_resource)


query_resource = _resource_execution_handlers['query_resource']
app.post("/api/v1/resources/{res_id}/query", response_model=ResourceQueryRecord)(query_resource)


invoke_resource = _resource_execution_handlers['invoke_resource']
app.post("/api/v1/resources/{res_id}/invoke", response_model=ResourceQueryRecord)(invoke_resource)


list_resource_queries = _resource_execution_handlers['list_resource_queries']
app.get("/api/v1/resources/{res_id}/queries", response_model=list[ResourceQueryRecord])(list_resource_queries)


resource_stats = _resource_execution_handlers['resource_stats']
app.get("/api/v1/resources/{res_id}/stats")(resource_stats)


resource_categories = _resource_execution_handlers['resource_categories']
app.get("/api/v1/resources/{res_id}/categories")(resource_categories)


resource_drilldown = _resource_execution_handlers['resource_drilldown']
app.post("/api/v1/resources/{res_id}/drilldown")(resource_drilldown)


resource_document = _resource_execution_handlers['resource_document']
app.get("/api/v1/resources/{res_id}/document")(resource_document)


# ---------- 任务对象（§13 轻工作台：定时/周期/事件触发） ----------

TaskToggleRequest = _request_models.TaskToggleRequest


TaskTrialRequest = _request_models.TaskTrialRequest


# 正在运行任务的取消事件（task_id -> Event）。停止请求设置事件，运行底座据此取消/kill。
_RUNNING_EVENTS: dict[str, threading.Event] = {}


from .services import task_execution as task_execution_api

_task_execution_handlers = task_execution_api.create_handlers(
    freeze_locale_context=_freeze_call_locale,
    original_name=__name__,
    get_FILES_DIR=lambda: FILES_DIR,
    get_RUNNING_EVENTS=lambda: _RUNNING_EVENTS,
    _audit_record=lambda *args, **kwargs: _audit_record(*args, **kwargs),
    _call__execute_run=lambda *args, **kwargs: _execute_run(*args, **kwargs),
    _call__execute_task_run=lambda *args, **kwargs: _execute_task_run(*args, **kwargs),
    _call__own_task=lambda *args, **kwargs: _own_task(*args, **kwargs),
    _call__principal_for_task=lambda *args, **kwargs: _principal_for_task(*args, **kwargs),
    get_file_store=lambda: file_store,
    get_current_account=get_current_account,
    hosting_call_capability=lambda *args, **kwargs: hosting_call_capability(*args, **kwargs),
    now_iso=lambda *args, **kwargs: now_iso(*args, **kwargs),
    principal_from=lambda *args, **kwargs: principal_from(*args, **kwargs),
    get_runtime=lambda: runtime,
    get_storage_control_store=lambda: storage_control_store,
    get_store=lambda: store,
    get_task_store=lambda: task_store,
    get_tenant_store=lambda: tenant_store,
    native_memory_tick=_native_memory_tick,
)

_own_task = _task_execution_handlers['_own_task']


_principal_for_task = _task_execution_handlers['_principal_for_task']


_execute_run = _task_execution_handlers['_execute_run']


_execute_task_run = _task_execution_handlers['_execute_task_run']


define_task = _task_execution_handlers['define_task']
app.post("/api/v1/tasks", response_model=Task, status_code=201)(define_task)


list_tasks = _task_execution_handlers['list_tasks']
app.get("/api/v1/tasks", response_model=list[Task])(list_tasks)


list_all_task_runs = _task_execution_handlers['list_all_task_runs']
app.get("/api/v1/tasks/runs", response_model=list[TaskRunRecord])(list_all_task_runs)


get_task = _task_execution_handlers['get_task']
app.get("/api/v1/tasks/{task_id}", response_model=Task)(get_task)


update_task = _task_execution_handlers['update_task']
app.put("/api/v1/tasks/{task_id}", response_model=Task)(update_task)


delete_task = _task_execution_handlers['delete_task']
app.delete("/api/v1/tasks/{task_id}", status_code=204)(delete_task)


toggle_task = _task_execution_handlers['toggle_task']
app.post("/api/v1/tasks/{task_id}/toggle", response_model=Task)(toggle_task)


stop_task = _task_execution_handlers['stop_task']
app.post("/api/v1/tasks/{task_id}/stop", response_model=Task)(stop_task)


# B2：人工解除卡在「运行中/停止中」的任务（二次确认由界面承担，后端落审计）
force_release_task = _task_execution_handlers['force_release_task']
app.post("/api/v1/tasks/{task_id}/release", response_model=Task)(force_release_task)


run_task = _task_execution_handlers['run_task']
app.post("/api/v1/tasks/{task_id}/run", response_model=TaskRunRecord)(run_task)


trial_task = _task_execution_handlers['trial_task']
app.post("/api/v1/tasks/{task_id}/trial", response_model=TaskRunRecord)(trial_task)


trial_draft = _task_execution_handlers['trial_draft']
app.post("/api/v1/tasks/trial", response_model=TaskRunRecord)(trial_draft)


list_task_runs = _task_execution_handlers['list_task_runs']
app.get("/api/v1/tasks/{task_id}/runs", response_model=list[TaskRunRecord])(list_task_runs)


RefinePromptRequest = _request_models.RefinePromptRequest

refine_task_prompt = _task_execution_handlers['refine_task_prompt']
app.post("/api/v1/tasks/refine-prompt")(refine_task_prompt)


# ---------- 插件统一改名（Ben 明确要求：所有插件均支持改名） ----------

from .api import plugin_governance as plugin_governance_api
_plugin_governance_handlers = plugin_governance_api.create_handlers(
    lambda: store,
    lambda: resource_store,
    lambda: tool_store,
    lambda: plugin_store,
    lambda: audit_store,
    require_permission,
    get_current_account,
    lambda *a, **k: _plugin_kind_of(*a, **k),
    lambda *a, **k: discover_plugins(*a, **k),
    lambda *a, **k: hosting_get_host(*a, **k),
    lambda *a, **k: _plugin_deps_status(*a, **k),
    lambda *a, **k: plugin_assets(*a, **k),
    lambda *a, **k: read_plugin_meta(*a, **k),
    lambda *a, **k: default_config_from_meta(*a, **k),
    lambda *a, **k: _tool_available(*a, **k),
    lambda *a, **k: _require_plugin_test_gate(*a, **k),
    get_consumers=lambda: resource_consumer_inventory(hosting_get_host()),
)

PluginRenameRequest = plugin_governance_api.PluginRenameRequest

rename_plugin = _plugin_governance_handlers['rename_plugin']
app.patch("/api/v1/plugins/{plugin_id}/rename")(rename_plugin)


# ---------- 存储控制（§28 / 自动化任务交接 §3：资料库 + 运行记录 每用户配额与定期删除） ----------

StorageControlRequest = _request_models.StorageControlRequest
from .services import configuration_support as configuration_support_api

_configuration_support_handlers = configuration_support_api.create_handlers(
    get_PRODUCT_CONFIG_PATH=lambda: PRODUCT_CONFIG_PATH,
    _call__credential_for=lambda *args, **kwargs: _credential_for(*args, **kwargs),
    _call__mask_key=lambda *args, **kwargs: _mask_key(*args, **kwargs),
    get_credential_store=lambda: credential_store,
    get_current_account=get_current_account,
    require_permission=require_permission,
)

_sanitize_storage_config = _configuration_support_handlers['_sanitize_storage_config']


_resolve_config_tenant = _configuration_support_handlers['_resolve_config_tenant']


_require_config_write_tenant = _configuration_support_handlers['_require_config_write_tenant']


from .conversation_mounts import available_assets as _available_chat_assets
from .auth import account_context


from .hosting import plugin_readiness_scope


@plugin_readiness_scope()
def _chat_assets(account, mounted_only=True, chat_only=True, include_unavailable=False, *, surface='conversation'):
    from .plugin_governance_display import shortcut_only_assets, tenant_map
    from .conversation_mounts import foundation_rows
    live = account_context(account['account_id']) if account else None
    if not live or live.get('tenant_id') != account.get('tenant_id'):
        return []
    rows = _available_chat_assets(account, store, resource_store, asset_mount_store,
                                 plugin_ready, lambda _aid: live, mounted_only, chat_only,
                                 include_unavailable=include_unavailable,surface=surface,
                                 display_flags=tenant_map(_plugin_settings_store, live['tenant_id']))
    if include_unavailable:
        rows.extend(foundation_rows(live, plugin_ready))
        from .plugin_dialogue import system_dialogue_rows
        rows.extend({**r, 'scope': 'foundation', 'status': 'ready',
                     'reason': '按当前权限与系统声明提供，无需个人重复挂载'}
                    for r in system_dialogue_rows(live, plugin_ready))
    if surface == 'selection':
        excluded = shortcut_only_assets(plugin_assets(), live)
        rows = [row for row in rows if row.get('asset_id') not in excluded]
    return rows


def _professional_profile_access(account, plugin_id, metadata):
    """Reuse the current business grant and dialogue-availability consumers."""
    live = account_context(account.get("account_id")) if isinstance(account, dict) else None
    if not live or live.get("tenant_id") != account.get("tenant_id"):
        raise HTTPException(status_code=404, detail="专业会话能力不存在或未获授权")
    from .business_access import require_plugin_grant
    require_plugin_grant(live, plugin_id, resource_store, tool_store, metadata)

    host = hosting_get_host()
    manifest = getattr(host, "manifests", {}).get(plugin_id)
    if manifest is None:
        raise HTTPException(status_code=404, detail="专业会话能力不可用")
    from .dialogue_profiles import professional_provider_readiness
    interface = (metadata.get("hosting") or {}).get("dialogue_profile", {}).get("provider_interface")
    readiness, _loaded_version = professional_provider_readiness(host, plugin_id, interface)
    if readiness:
        raise HTTPException(status_code=503, detail="专业会话插件未就绪，请在插件治理中查看运行状态；已有工作和结果保留。")
    if getattr(manifest, "kind", metadata.get("kind")) == "system":
        from .plugin_dialogue import system_dialogue_rows
        rows = system_dialogue_rows(live, plugin_ready)
    else:
        # The same active, organization-granted, ready and personally mounted
        # chat assets that expose ordinary plugin dialogue tools gate the UI.
        rows = _chat_assets(live, mounted_only=True, chat_only=True)
    if not any(row.get("plugin") == plugin_id for row in rows):
        raise HTTPException(status_code=403, detail="该业务能力未启用、未授权或未挂载到当前对话")


from .api import personal_configuration as personal_configuration_api

_personal_configuration_handlers = personal_configuration_api.create_handlers(
    _audit_record=lambda *args, **kwargs: _audit_record(*args, **kwargs),
    _find_capability=lambda *args, **kwargs: _find_capability(*args, **kwargs),
    _find_resource=lambda *args, **kwargs: _find_resource(*args, **kwargs),
    _require_config_write_tenant=lambda *args, **kwargs: _require_config_write_tenant(*args, **kwargs),
    _resolve_config_tenant=lambda *args, **kwargs: _resolve_config_tenant(*args, **kwargs),
    _sanitize_storage_config=lambda *args, **kwargs: _sanitize_storage_config(*args, **kwargs),
    get_asset_mount_store=lambda: asset_mount_store,
    get_context_config_store=lambda: context_config_store,
    get_current_account=get_current_account,
    get_storage_control_store=lambda: storage_control_store,
    get_tenant_store=lambda: tenant_store,
    get_chat_assets=lambda *args, **kwargs: _chat_assets(*args, **kwargs),
    get_account_context=account_context,
)

get_storage_control = _personal_configuration_handlers['get_storage_control']
app.get("/api/v1/admin/storage-control")(get_storage_control)


set_storage_control = _personal_configuration_handlers['set_storage_control']
app.put("/api/v1/admin/storage-control")(set_storage_control)


ContextConfigRequest = _request_models.ContextConfigRequest


get_context_config = _personal_configuration_handlers['get_context_config']
app.get("/api/v1/admin/context-config")(get_context_config)


set_context_config = _personal_configuration_handlers['set_context_config']
app.put("/api/v1/admin/context-config")(set_context_config)


AssetMountRequest = _request_models.AssetMountRequest


get_my_asset_mounts = _personal_configuration_handlers['get_my_asset_mounts']
app.get("/api/v1/me/asset-mounts")(get_my_asset_mounts)


mount_asset = _personal_configuration_handlers['mount_asset']
app.post("/api/v1/me/asset-mounts")(mount_asset)


unmount_asset = _personal_configuration_handlers['unmount_asset']
app.delete("/api/v1/me/asset-mounts")(unmount_asset)

get_my_chat_assets = _personal_configuration_handlers['get_my_chat_assets']
app.get("/api/v1/me/chat-assets")(get_my_chat_assets)
get_account_asset_mounts = _personal_configuration_handlers['get_account_asset_mounts']
app.get("/api/v1/accounts/{aid}/asset-mounts")(get_account_asset_mounts)
mount_account_asset = _personal_configuration_handlers['mount_account_asset']
app.post("/api/v1/accounts/{aid}/asset-mounts")(mount_account_asset)
unmount_account_asset = _personal_configuration_handlers['unmount_account_asset']
app.delete("/api/v1/accounts/{aid}/asset-mounts")(unmount_account_asset)



my_storage_usage = _personal_configuration_handlers['my_storage_usage']
app.get("/api/v1/me/storage-usage")(my_storage_usage)


from .api import directory as directory_api
from .hosting import get_host as _directory_get_host

_directory_handlers = directory_api.create_handlers(
    get_directory=lambda: _directory_get_host().services.get("directory"),
    get_current_account=get_current_account,
)
_me_directory = _directory_handlers["list_directory"]


app.get("/api/v1/me/directory")(_me_directory)


# ---------- 记忆（§22.2 三层记忆 / §22.3 结论 + 证据链） ----------

from .services import conversation_context as conversation_context_api

_conversation_context_handlers = conversation_context_api.create_handlers(
    get_GREETING_WORDS=lambda: GREETING_WORDS,
    get_INCOMPLETE_HINTS=lambda: _INCOMPLETE_HINTS,
    get_MISSING_HINTS=lambda: _MISSING_HINTS,
    get_MOUNT_CHAT=lambda: _MOUNT_CHAT,
    get_NEGATIVE_HINTS=lambda: _NEGATIVE_HINTS,
    _resolve_file_ids_raw=lambda *args, **kwargs: _resolve_file_ids_raw(*args, **kwargs),
    _system_principal=lambda *args, **kwargs: _system_principal(*args, **kwargs),
    get_conv_store=lambda: conv_store,
    find_capability=lambda *args, **kwargs: find_capability(*args, **kwargs),
    find_resource=lambda *args, **kwargs: find_resource(*args, **kwargs),
    parse_command=lambda *args, **kwargs: parse_command(*args, **kwargs),
    get_resource_store=lambda: resource_store,
    get_runtime=lambda: runtime,
    get_store=lambda: store,
)

_clean_conclusion = _conversation_context_handlers['_clean_conclusion']


_formal_calibers = _conversation_context_handlers['_formal_calibers']


from .api import memory_endpoints as memory_endpoints_api

_memory_endpoints_handlers = memory_endpoints_api.create_handlers(
    _formal_calibers=lambda *args, **kwargs: _formal_calibers(*args, **kwargs),
    _personal_memory_config=lambda *args, **kwargs: _personal_memory_config(*args, **kwargs),
    _require_owned_memory=lambda *args, **kwargs: _require_owned_memory(*args, **kwargs),
    get_context_config_store=lambda: context_config_store,
    get_conv_store=lambda: conv_store,
    get_current_account=get_current_account,
    _call_get_memory_proposal=lambda *args, **kwargs: get_memory_proposal(*args, **kwargs),
    get_memory_store=lambda: memory_store,
    memory_summary=lambda *args, **kwargs: memory_summary(*args, **kwargs),
    require_permission=require_permission,
    get_runtime=lambda: runtime,
    get_store=lambda: store,
)

get_memory_summary = _memory_endpoints_handlers['get_memory_summary']
app.get("/api/v1/memory/summary")(get_memory_summary)


# ---------- 治理（§14 人工确认 / §24 治理归后台） ----------

from .api.audit import create_handler as create_audit_handler

app.get("/api/v1/audit")(create_audit_handler(lambda: audit_store, require_permission("platform:admin")))


DevFeedbackRequest = _request_models.DevFeedbackRequest


DevFeedbackMarkRequest = _request_models.DevFeedbackMarkRequest


from .api import development_feedback as development_feedback_api

_development_feedback_handlers = development_feedback_api.create_handlers(
    get_audit_store=lambda: audit_store,
    get_current_account=get_current_account,
    require_permission=require_permission,
)

record_dev_feedback = _development_feedback_handlers['record_dev_feedback']
app.post("/api/v1/dev-feedback", status_code=201)(record_dev_feedback)


list_dev_feedback = _development_feedback_handlers['list_dev_feedback']
app.get("/api/v1/dev-feedback")(list_dev_feedback)


mark_dev_feedback = _development_feedback_handlers['mark_dev_feedback']
app.patch("/api/v1/dev-feedback/{fid}")(mark_dev_feedback)


delete_dev_feedback = _development_feedback_handlers['delete_dev_feedback']
app.delete("/api/v1/dev-feedback/{fid}")(delete_dev_feedback)


from .api import organization_access as organization_access_api

_organization_access_handlers = organization_access_api.create_handlers(
    require_permission=require_permission,
    get_resource_store=lambda: resource_store,
    get_store=lambda: store,
    get_tenant_store=lambda: tenant_store,
)

publish_queue = _organization_access_handlers['publish_queue']
app.get("/api/v1/publish/queue")(publish_queue)


# ---------- 多租户（§17 租户 / 组织 / 账号 / 角色权限） ----------

from .api import accounts as accounts_api
_account_handlers = accounts_api.create_handlers(
    lambda: tenant_store, require_permission, lambda *a, **k: _tenant_license(*a, **k),
)

TenantRequest = accounts_api.TenantRequest


TenantUpdateRequest = accounts_api.TenantUpdateRequest


TenantRenewRequest = accounts_api.TenantRenewRequest


OrgRequest = accounts_api.OrgRequest


AccountRequest = accounts_api.AccountRequest


AccountUpdateRequest = accounts_api.AccountUpdateRequest


OrgCapabilitiesRequest = _request_models.OrgCapabilitiesRequest


OrgRightsRequest = _request_models.OrgRightsRequest


_tenant_license = _configuration_support_handlers['_tenant_license']

from .api.iam_governance import create_router as create_iam_governance_router
from .api.identity_federation import create_router as create_identity_router, federation_error
from .federation_store import FederationError

app.add_exception_handler(FederationError, federation_error)
app.include_router(create_identity_router(lambda: tenant_store, get_current_account, account_context,
                                          lambda token: AuthProvider(tenant_store).revoke_audited_session(token),
                                          get_plugin_settings_service=lambda: _plugin_settings_service,
                                          application=app))
app.include_router(create_iam_governance_router(lambda: tenant_store, _tenant_license))
list_tenants = _account_handlers['list_tenants']
app.get("/api/v1/tenants")(list_tenants)


create_tenant = _account_handlers['create_tenant']
app.post("/api/v1/tenants", status_code=201)(create_tenant)


update_tenant = _account_handlers['update_tenant']
app.patch("/api/v1/tenants/{tid}")(update_tenant)


renew_tenant = _account_handlers['renew_tenant']
app.post("/api/v1/tenants/{tid}/renew")(renew_tenant)


delete_tenant = _account_handlers['delete_tenant']
app.delete("/api/v1/tenants/{tid}")(delete_tenant)


list_orgs = _account_handlers['list_orgs']
app.get("/api/v1/tenants/{tid}/orgs")(list_orgs)


create_org = _account_handlers['create_org']
app.post("/api/v1/tenants/{tid}/orgs", status_code=201)(create_org)


update_org = _account_handlers['update_org']
app.patch("/api/v1/orgs/{oid}")(update_org)


delete_org = _account_handlers['delete_org']
app.delete("/api/v1/orgs/{oid}")(delete_org)


list_accounts = _account_handlers['list_accounts']
app.get("/api/v1/accounts")(list_accounts)


create_account = _account_handlers['create_account']
app.post("/api/v1/accounts", status_code=201)(create_account)


update_account = _account_handlers['update_account']
app.patch("/api/v1/accounts/{aid}")(update_account)


delete_account = _account_handlers['delete_account']
app.delete("/api/v1/accounts/{aid}")(delete_account)


set_org_capabilities = _organization_access_handlers['set_org_capabilities']
app.post("/api/v1/orgs/{oid}/capabilities")(set_org_capabilities)


set_org_rights = _organization_access_handlers['set_org_rights']
app.post("/api/v1/orgs/{oid}/rights")(set_org_rights)


# ---------- 资料库（文件元数据） ----------

FileDefineRequest = _request_models.FileDefineRequest


from .store import FILES_DIR


from .services import library_support as library_support_api

_library_support_handlers = library_support_api.create_handlers(
    get_FILES_DIR=lambda: FILES_DIR,
    get_file_store=lambda: file_store,
    resolve_account=lambda *args, **kwargs: resolve_account(*args, **kwargs),
)

_disk_path = _library_support_handlers['_disk_path']


_own_file = _library_support_handlers['_own_file']


_own_file_write = _library_support_handlers['_own_file_write']


_account_from_token_or_header = _library_support_handlers['_account_from_token_or_header']


from .file_routes import install_file_routes
install_file_routes(app, get_current_account, lambda: file_store, lambda fid,name: _disk_path(fid,name),
                    lambda *args: hosting_call(*args), principal_from,
                    lambda: storage_control_store, lambda: conv_store)


from .api import library_files as library_file_api

FileFolderRequest = library_file_api.FileFolderRequest
FileShareRequest = library_file_api.FileShareRequest
FileFavoriteRequest = library_file_api.FileFavoriteRequest
_library_file_handlers = library_file_api.create_handlers(
    lambda: file_store, lambda: storage_control_store, lambda: FILES_DIR, get_current_account,
    lambda *a: _disk_path(*a), lambda *a: _own_file(*a), lambda *a: _own_file_write(*a),
    lambda *a: _account_from_token_or_header(*a), lambda *a: hosting_call(*a), lambda *a: principal_from(*a),
    get_conv_store=lambda: conv_store,
    own_conversation=lambda cid, acct: _own_conversation(cid, acct),
)
list_files = _library_file_handlers["list_files"]
app.get("/api/v1/files")(list_files)
set_file_folder = _library_file_handlers["set_file_folder"]
app.patch("/api/v1/files/{fid}/folder")(set_file_folder)
set_file_shared = _library_file_handlers["set_file_shared"]
app.patch("/api/v1/files/{fid}/share")(set_file_shared)
upload_file = _library_file_handlers["upload_file"]
from .intake_upload import bounded_upload_route
app.router.add_api_route("/api/v1/files/upload", upload_file, methods=["POST"],
                         route_class_override=bounded_upload_route(
                             get_current_account,
                             get_admission_root=lambda: Path(file_store.db_path).parent / "datasets" / "upload-admission"))
delete_file = _library_file_handlers["delete_file"]
app.delete("/api/v1/files/{fid}")(delete_file)
favorite_file = _library_file_handlers["favorite_file"]
app.post("/api/v1/files/{fid}/favorite")(favorite_file)
download_file = _library_file_handlers["download_file"]
app.get("/api/v1/files/{fid}/download")(download_file)
preview_file = _library_file_handlers["preview_file"]
app.get("/api/v1/files/{fid}/preview")(preview_file)


def copy_file_to_my_library(fid: str, acct: dict = Depends(get_current_account)):
    """文件转存为本人独立副本（maintenance）：沿 platform.files.share.v1。"""
    from .hosting import get_host, principal_from
    service = get_host().services.get("file_share")
    if service is None:
        raise HTTPException(503, "文件分享服务暂不可用")
    result = service.copy(fid, principal_from(acct))
    if not result.get("ok"):
        raise HTTPException(403, result.get("error") or "无权转存")
    return result


app.post("/api/v1/files/{fid}/copy")(copy_file_to_my_library)
open_file = _library_file_handlers["open_file"]
app.get("/api/v1/files/{fid}/open")(open_file)


# ---------- 对话（§2.7 Chat First · 意图识别先行） ----------

GREETING_WORDS = ("你好", "您好", "在吗", "早上好", "下午好", "晚上好", "hi", "hello", "hey",
                  "谢谢", "感谢", "多谢", "辛苦了")


Selection = _request_models.Selection


ChatRequest = _request_models.ChatRequest


CondenseRequest = _request_models.CondenseRequest


from .services import conversation_execution as conversation_execution_api

def _model_images_enabled_for(account, **kwargs):
    from .model_image_inputs import model_images_enabled
    return model_images_enabled(credential_store, account, **kwargs)

# Explicit opt-in for the approved isolated pair. Ordinary deployments expose no bridge.
_user_action_source = None
if os.environ.get('DSH_USER_ACTION_EVENTS_CONFIG'):
    from .api.user_action_events import (
        IsolatedCordisChanges, UserActionEvents, UserActionSource, isolated_action_config,
        live_session_for, mount_source_actions,
    )

    _action_config = json.loads(Path(os.environ['DSH_USER_ACTION_EVENTS_CONFIG']).read_bytes())
    _action_binding, _isolated_changes = isolated_action_config(_action_config, tenant_store.db_path)
    _action_events = UserActionEvents(_action_binding)
    _action_coordinator = (IsolatedCordisChanges(_isolated_changes, _action_events,
        lambda: app.state.plugin_runtime, lambda account_id: account_context(account_id),
        live_session_for(tenant_store.db_path)) if _isolated_changes else None)
    _user_action_source = UserActionSource(_action_events, coordinator=_action_coordinator,
        tls_context=(_isolated_changes or {}).get('tls_context'))
    mount_source_actions(app, _user_action_source, lambda authorization: get_current_account(authorization))
    app.state.user_action_source = _user_action_source


_conversation_execution_handlers = conversation_execution_api.create_handlers(
    get_model_images_enabled=_model_images_enabled_for,
    MemoryStore=lambda *args, **kwargs: MemoryStore(*args, **kwargs),
    get_DIALOGUE_TOOLS=lambda: _DIALOGUE_TOOLS,
    get_MOUNT_CHAT=lambda: _MOUNT_CHAT,
    get_chat_assets=lambda *args, **kwargs: _chat_assets(*args, **kwargs),
    _apply_capability_patch=lambda *args, **kwargs: _apply_capability_patch(*args, **kwargs),
    _asr_config=lambda *args, **kwargs: _asr_config(*args, **kwargs),
    _collect_image_paths=lambda *args, **kwargs: _collect_image_paths(*args, **kwargs),
    _compact_conversation=lambda *args, **kwargs: _compact_conversation(*args, **kwargs),
    _call__dialogue_agent=lambda *args, **kwargs: _dialogue_agent(*args, **kwargs),
    _call__dialogue_tools_for=lambda *args, **kwargs: _dialogue_tools_for(*args, **kwargs),
    _effective_memory_config=lambda *args, **kwargs: _effective_memory_config(*args, **kwargs),
    _find_capability=lambda *args, **kwargs: _find_capability(*args, **kwargs),
    _find_resource=lambda *args, **kwargs: _find_resource(*args, **kwargs),
    _ndjson=lambda *args, **kwargs: _ndjson(*args, **kwargs),
    _own_conversation=lambda *args, **kwargs: _own_conversation(*args, **kwargs),
    _parse_command=lambda *args, **kwargs: _parse_command(*args, **kwargs),
    _remember_style=lambda *args, **kwargs: _remember_style(*args, **kwargs),
    _resolve_file_ids=lambda *args, **kwargs: _resolve_file_ids(*args, **kwargs),
    _schedule_memory_capture=lambda *args, **kwargs: _schedule_memory_capture(*args, **kwargs),
    _style_instruction=lambda *args, **kwargs: _style_instruction(*args, **kwargs),
    _visible_caps=lambda *args, **kwargs: _visible_caps(*args, **kwargs),
    _visible_res=lambda *args, **kwargs: _visible_res(*args, **kwargs),
    get_chat_log_store=lambda: chat_log_store,
    _call_chat_stream=lambda *args, **kwargs: chat_stream(*args, **kwargs),
    get_context_config_store=lambda: context_config_store,
    get_conv_store=lambda: conv_store,
    get_dialogue_store=lambda: dialogue_store,
    effective_config=lambda *args, **kwargs: effective_config(*args, **kwargs),
    expand_attachments=lambda *args, **kwargs: expand_attachments(*args, **kwargs),
    get_file_store=lambda: file_store,
    get_current_account=get_current_account,
    get_goal_store=lambda: goal_store,
    hosting_call=lambda *args, **kwargs: hosting_call(*args, **kwargs),
    get_memory_store=lambda: memory_store,
    parse_edit_intent=lambda *args, **kwargs: parse_edit_intent(*args, **kwargs),
    plugin_ready=lambda *args, **kwargs: plugin_ready(*args, **kwargs),
    principal_from=lambda *args, **kwargs: principal_from(*args, **kwargs),
    get_resource_store=lambda: resource_store,
    get_runtime=lambda: runtime,
    should_auto_compact=lambda *args, **kwargs: should_auto_compact(*args, **kwargs),
    get_store=lambda: store,
    get_account_context=lambda aid: account_context(aid),
    get_execution_mode_snapshot=lambda acct, cid, requested: _execution_mode_snapshot_for(acct, cid, requested),
    get_completion_notices=lambda: get_plugin_completion_notices(),
    get_native_memory_capture=lambda: native_memory_capture,
)

condense_voice = _conversation_execution_handlers['condense_voice']
app.post("/api/v1/chat/condense")(condense_voice)


_asr_config = _configuration_support_handlers['_asr_config']


recognize_voice = _conversation_execution_handlers['recognize_voice']
app.post("/api/v1/asr/recognize")(recognize_voice)


_attach_suffix = _conversation_context_handlers['_attach_suffix']


_formal_caps = _conversation_context_handlers['_formal_caps']


_formal_res = _conversation_context_handlers['_formal_res']


# ---------- 会话指令与显式选择（CC-01–09 · 2026-09-16） ----------
from .conversation_commands import find_capability, find_resource, parse_command, resolve_file_ids as _resolve_file_ids_raw, should_auto_compact
from . import conversation_commands as _compat_conversation_commands
gate_inputs = _compat_conversation_commands.gate_inputs


_parse_command = _conversation_context_handlers['_parse_command']


_resolve_file_ids = _conversation_context_handlers['_resolve_file_ids']


_collect_image_paths = _conversation_context_handlers['_collect_image_paths']


_find_capability = _conversation_context_handlers['_find_capability']


_find_resource = _conversation_context_handlers['_find_resource']


_compact_conversation = _conversation_context_handlers['_compact_conversation']


# 能力挂载面（决定账 §15 挂载/权限）：卡片自身选择「挂任务 / 挂对话 / 都挂 / 不挂」。
# 挂对话(chat)=在对话里可被办事意图调用并进上下文；挂任务(task)=后台任务面（TaskStore，暂未接线）；
# both=两面都挂；none=不挂。chat 是默认，保证「办事在对话里发生」这条主线默认可用。
_MOUNT_TASK = ("task", "both")   # 后台任务面（预留，后续接 TaskStore）
_MOUNT_CHAT = ("chat", "both")   # 对话面：对话里的办事调用 + 意图识别上下文
_MOUNT_ANY = ("task", "chat", "both")


from .services import asset_visibility as asset_visibility_api

_asset_visibility_handlers = asset_visibility_api.create_handlers(
    get_MOUNT_ANY=lambda: _MOUNT_ANY,
    get_MOUNT_CHAT=lambda: _MOUNT_CHAT,
    get_resource_store=lambda: resource_store,
    get_store=lambda: store,
)

_visible_caps = _asset_visibility_handlers['_visible_caps']


_visible_res = _asset_visibility_handlers['_visible_res']


_is_greeting = _conversation_context_handlers['_is_greeting']


# 自然语言关键词路由表：定义在「意图识别」对话控制插件，可在后台「系统配置 → 意图识别」编辑；
# 运行时从配置读取并解析（决定账 §9）。


# ---------- 回复风格沉淀（style 对话插件：默认配置 + 已沉淀画像 + 即时指令） ----------
# 多用户个性化：画像按 tenant 键控（sandbox/style-profiles.json = {tenant: {concise, explain, charts, metaphor}}）。
# 日后接用户登录（account）后，把键从 tenant 换成 account_id 即可升级为「每人一套」，机制不变。
_STYLE_PROFILE_PATH = _WORKSPACE_ROOT / "sandbox" / "style-profiles.json"

_STYLE_HINTS = {
    "concise": ("干练", "简洁", "简练", "简短", "别啰嗦", "少说点", "直接点", "说重点", "长话短说", "只给结论"),
    "explain": ("详细", "展开", "多讲", "细说", "具体点", "看不懂", "不懂", "解释一下", "说明白", "通俗点"),
    "charts": ("图表", "表格", "画图", "可视化", "列个表", "列表"),
    "metaphor": ("比喻", "打个比方", "类比", "举个例子"),
}


from .services import conversation_style as conversation_style_api

_conversation_style_handlers = conversation_style_api.create_handlers(
    get_STYLE_HINTS=lambda: _STYLE_HINTS,
    get_STYLE_PROFILE_PATH=lambda: _STYLE_PROFILE_PATH,
    _call__learn_style=lambda *args, **kwargs: _learn_style(*args, **kwargs),
    _call__style_profile=lambda *args, **kwargs: _style_profile(*args, **kwargs),
    _call__style_profiles=lambda *args, **kwargs: _style_profiles(*args, **kwargs),
)

_style_profiles = _conversation_style_handlers['_style_profiles']


_save_style_profiles = _conversation_style_handlers['_save_style_profiles']


_style_profile = _conversation_style_handlers['_style_profile']


_learn_style = _conversation_style_handlers['_learn_style']


_style_instruction = _conversation_style_handlers['_style_instruction']


_remember_style = _conversation_style_handlers['_remember_style']



_GOAL_RE = re.compile(r"\[GOAL\]\s*(\{.*?\})\s*\[/GOAL\]", re.DOTALL)
_DATA_SQL_RE = re.compile(r"\[DATA_SQL\]\s*(.*?)\s*\[/DATA_SQL\]", re.DOTALL)

# 问数结果缓存（L1）：SQL 文本 → (时间戳, 结果)。重复问直接命中，不重扫 Hive。
# SQL 执行统计（L3 汇总表依据）：每个 SQL 执行次数 + 累计耗时，供「总问的物化成汇总表」决策。

# 精简 schema 目录（128 表 × 全部列，一行一表「库.表(列1, 列2, ...)」，~71KB）：
# 数据类问题直接注入提示词，让 agent 不再 grep/read 160KB 建表 SQL（省掉最贵的来回读表轮次）。
# 全列保留 = 决定账 #19「完整上下文」正确性不变；单一权威仍来自 create_tables.sql（schema_catalog 解析）。




from .services import data_dialogue as data_dialogue_api

_data_dialogue_handlers = data_dialogue_api.create_handlers(
    get_DATA_HINTS=lambda: _DATA_HINTS,
    get_DATA_SQL_RE=lambda: _DATA_SQL_RE,
    get_GOAL_RE=lambda: _GOAL_RE,
)









# 数据问句特征：命中才注入 schema 目录（政策/闲聊不注，省 token）。
_DATA_HINTS = ("多少", "数量", "人数", "金额", "统计", "排名", "占比", "比例", "参保率", "人次",
               "数据", "平均值", "合计", "总共", "最高", "最低", "前10", "前十", "排名前",
               "有几张", "几张表", "哪些表", "有多少")


_is_data_question = _data_dialogue_handlers['_is_data_question']


# 高频指标 → 正确字段速查（决定账 #19 问数正确性校准）：同表多列易混（「结算金额」误取 MEDFEE_SUMAMT 而非
# FUND_PAY_SUMAMT 这类），写 SQL 时按此取列。单一权威仍是 create_tables.sql + 口径库，这里只把最常见字段语义直接给 agent。


_parse_goal_block = _data_dialogue_handlers['_parse_goal_block']


_parse_data_sql_block = _data_dialogue_handlers['_parse_data_sql_block']


_run_data_sql = _data_dialogue_handlers['_run_data_sql']


_data_answer = _data_dialogue_handlers['_data_answer']


# ---------- 对话工具循环（决定账 #19 落地：function calling，方案 B） ----------


_DIALOGUE_TOOLS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "read_project_doc",
            "description": (
                "Read a document in the current project by title or exact document ID. "
                "Original title or literal title fragment only, without translation. "
                "If a document is returned, use it directly. "
                "An empty title lists authorized candidates without their bodies. "
                "Use a selected candidate's document_id."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Original title text"},
                    "document_id": {"type": "string", "description": "Exact project document ID"},
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_project_docs",
            "description": (
                "Literal keyword search in current project documents. Search topics before answering. "
                "In the first call use short terms in the source language. If unknown, put the precise "
                "Simplified Chinese topic first, then terms in the user's language and English, without duplicates. "
                "Keep explicitly quoted terms unchanged. Cite sufficient matching excerpts without rereading. "
                "For an unmatched topic, list candidates with read_project_doc and an empty title, then read a relevant "
                "candidate by ID. For an explicit exact-text search, report zero matches without broadening it."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "terms": {"type": "array", "minItems": 1, "maxItems": 3,
                              "items": {"type": "string", "minLength": 2, "maxLength": 80}},
                },
                "required": ["terms"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_scheduled_task",
            "description": "为用户创建一次性或重复定时任务（到期自动执行）。仅在用户明确要求安排时调用，抱怨或陈述习惯不算创建授权。频率与时间来自用户要求，相对时间按本轮参考资料host_time中的宿主当前时间计算，缺时间先问。每轮调用前先用register_conversation_targets登记operation，tool_name=create_scheduled_task，arguments绑定本次完整参数，focus_quote逐字引用本轮用户原话、source_refs=[input:0]。第一次不传confirm，返回summary作为确认问句；用户下一条明确同意后带confirm=true、同一token及原提案完整参数调用。用户明确取消时不要调用本工具，说明尚未创建；修改内容或时间须重新提案。宿主按可信回执记录等待或完成，不额外调用update_analysis记账；最后回复确认问句或真实创建回执。",
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string", "description": "任务每次要做什么，用用户原话，不改写不缩略"},
                    "name": {"type": "string", "description": "任务名称，不超过30字，概括这件事"},
                    "schedule": {
                        "type": "object",
                        "properties": {
                            "type": {"type": "string", "enum": ["daily", "weekdays", "weekly", "monthly", "once"], "description": "daily每天；weekdays每个工作日；weekly每周某天；monthly每月某号；once只执行一次"},
                            "at": {"type": "string", "description": "执行时间，北京时间 HH:MM"},
                            "weekday": {"type": "integer", "description": "weekly 必填，0=周一 到 6=周日"},
                            "day": {"type": "integer", "description": "monthly 必填，执行日 1-31"},
                            "date": {"type": "string", "description": "once 必填，YYYY-MM-DD"},
                        },
                        "required": ["type", "at"],
                    },
                    "confirm": {"type": "boolean", "description": "仅当用户已明确同意创建时传 true"},
                    "token": {"type": "string", "description": "第一次调用返回的 token，confirm 为 true 时必填"},
                },
                "required": ["prompt", "name", "schedule"],
            },
        },
    },
]


_dialogue_tools_for = _conversation_execution_handlers['_dialogue_tools_for']


_dialogue_continuations_for = _conversation_execution_handlers['_dialogue_continuations_for']


_dialogue_resume_source = _conversation_execution_handlers['_dialogue_resume_source']


_dialogue_operation_tools_for = _conversation_execution_handlers['_dialogue_operation_tools_for']

_dialogue_tool_executor = _conversation_execution_handlers['_dialogue_tool_executor']


# Host-only durable completion watcher. Instantiated by deployment lifespan or
# the trusted confirmation callback; normal chat does not resolve plugin status.
_completion_notices_instance = None
_completion_notices_lock = threading.Lock()


def get_plugin_completion_notices():
    global _completion_notices_instance
    with _completion_notices_lock:
        if _completion_notices_instance is None:
            from .services.plugin_completion_notices import create_host_adapter
            _completion_notices_instance = create_host_adapter(
                conv_store, account_context=account_context,
                get_chat_assets=_chat_assets, plugin_ready=plugin_ready,
                dialogue_tools_for=_dialogue_tools_for, hosting_call=hosting_call,
                principal_from=principal_from)
        return _completion_notices_instance


app.state.get_plugin_completion_notices = get_plugin_completion_notices


_build_memory_context = _conversation_execution_handlers['_build_memory_context']


def _dialogue_agent(msg: str, history: list[dict] | None, tenant: str = "default", attach_block: str = "",
                    account_id: str | None = None, conversation_id: str | None = None, recalled: str = "",
                    summary: str = "", plan: bool = False, trajectory: list[dict] | None = None,
                    reasoning_holder: dict | None = None, status_holder: dict | None = None,
                    account: dict | None = None, history_max: int = 12, preferred_tool: dict | None = None,
                    settings_override: dict | None = None, trial: bool = False, on_native_turn_started=None):
    """Common conversation execution; office formats stay in the hosted file plugin."""
    from .conversation_session import run_conversation
    import sys
    return (yield from run_conversation(sys.modules[__name__], msg, history, tenant, attach_block,
        account_id, conversation_id, summary, plan, trajectory, status_holder, account, history_max, preferred_tool,
        settings_override=settings_override, trial=trial, on_native_turn_started=on_native_turn_started))


from .api import conversation_settings as conversation_settings_api
_conversation_settings_handlers = conversation_settings_api.create_handlers(
    get_memory_store=lambda: memory_store,
    get_current_account=get_current_account,
    get_context_config_store=lambda: context_config_store,
    run_dialogue=lambda *a, **kw: _dialogue_agent(*a, **kw),
    ndjson=lambda value: _ndjson(value),
)
_conversation_settings_for = _conversation_settings_handlers['settings_for']
app._conversation_settings_for = _conversation_settings_for
app.get("/api/v1/me/conversation-settings")(_conversation_settings_handlers['get_settings'])
app.put("/api/v1/me/conversation-settings")(_conversation_settings_handlers['put_settings'])
app.post("/api/v1/me/conversation-trial")(_conversation_settings_handlers['trial'])


_dialogue_answer = _conversation_execution_handlers['_dialogue_answer']








# 知识类资源：主资源答不上来时互相兜底（问数查不到 → 政策/规则）。
# 为什么只兜这三个：实测「重大疾病有哪些」「看看长护人群有哪些」「长护险居民参保的政策」
# 都被关键词判给问数、问数答不出（0 条 / 该字段未接入），而政策库各命中 8 条——
# 这类问句问的是「目录/政策」不是「指标」。反向（政策 → 问数）故意不做：
# 没证据支持，且问数是慢路径（Hive+LLM）。
chat = _conversation_execution_handlers['chat']
app.post("/api/v1/chat")(chat)


# ---------- 目标模式（决定账 #19）：持久目标 + 状态跟踪 + 恢复 ----------
GoalStatusRequest = _request_models.GoalStatusRequest


from .api import goal_endpoints as goal_endpoints_api

_goal_endpoints_handlers = goal_endpoints_api.create_handlers(
    get_current_account=get_current_account,
    get_goal_store=lambda: goal_store,
)

list_goals = _goal_endpoints_handlers['list_goals']
app.get("/api/v1/goals")(list_goals)


set_goal_status = _goal_endpoints_handlers['set_goal_status']
app.post("/api/v1/goals/{gid}/status")(set_goal_status)


_INCOMPLETE_HINTS = ("正在", "进行中", "精读中", "子代理", "等待", "尚未", "稍后", "处理中", "本轮", "待子代理")
_MISSING_HINTS = ("还需要", "请补充", "请提供", "缺少", "缺失", "无法计算", "材料不全", "信息不足", "未提供", "无法完成", "无法生成", "缺数据")

_NEGATIVE_HINTS = ("太慢", "不对", "差", "生气", "着急", "没用", "失望", "错了", "垃圾", "真烂", "烦", "慢死")

# 问句特征：含这些词是「问」而非「办事」，快路径能力名匹配不劫持——
# 「异地就医手工报销需要什么材料」该查政策库，不是跑「异地就医手工报销」这个能力。




# 报销类办事诉求 → 直接跳「异地报销手工结算」工作台，不再跑能力在对话里结算（决定账 #28 工具化）

# 咨询类词：即使含「报销」，也是问政策/比例/范围，不是要办事（防「报销比例」误跳工作台）




# 明显非「办事」的信号：命中且不含能力名 → 跳过意图识别那次 LLM 调用，直接走单一对话 agent（决定账 #19 意图只判办事）。




_is_incomplete = _conversation_context_handlers['_is_incomplete']


_is_missing_query = _conversation_context_handlers['_is_missing_query']



# 条件追问（第二批·追问扩展）：短句且「只含条件/分组修饰、不含新指标」→ 继承上一轮完整问句。
# 覆盖：按月看/分月看/按年看/只看居民/只看职工/职工呢/居民呢/{区县}呢/{年份}呢。












_is_negative = _conversation_context_handlers['_is_negative']




_last_user_question = _conversation_context_handlers['_last_user_question']

from dsh_plugin_runtime.security import is_sensitive_action as _is_sensitive_action


_ndjson = _conversation_context_handlers['_ndjson']



















# 已接线生效的参数（settle 读取）+ 合法取值；用于校验「死参数/非法值」并在前台提示








_stream_capability = _capability_execution_handlers['_stream_capability']


from .services import memory_execution as memory_execution_api

_memory_execution_handlers = memory_execution_api.create_handlers(get_MEMORY_SWITCHES=lambda: _MEMORY_SWITCHES, _call__effective_memory_config=lambda *args, **kwargs: _effective_memory_config(*args, **kwargs), get_context_config_store=lambda: context_config_store, get_conv_store=lambda: conv_store, get_memory_store=lambda: memory_store)




chat_stream = _conversation_execution_handlers['chat_stream']
app.post("/api/v1/chat/stream")(chat_stream)


# ---------- 插件注册 / 发现 / 登记（§4.3 资源 = 插件 = 独立服务） ----------

PluginRegisterRequest = plugin_governance_api.PluginRegisterRequest


from .services import asset_support as asset_support_api

_asset_support_handlers = asset_support_api.create_handlers(

    get_file_store=lambda: file_store,
    hosting_call=lambda *args, **kwargs: hosting_call(*args, **kwargs),
    hosting_get_host=lambda *args, **kwargs: hosting_get_host(*args, **kwargs),
    is_retired_plugin=lambda *args, **kwargs: is_retired_plugin(*args, **kwargs),
    principal_from=lambda *args, **kwargs: principal_from(*args, **kwargs),
    get_resource_store=lambda: resource_store,
    get_runtime=lambda: runtime,
    get_store=lambda: store,
    get_tool_store=lambda: tool_store,
)

_plugin_deps_status = _asset_support_handlers['_plugin_deps_status']


discover_plugins_endpoint = _plugin_governance_handlers['discover_plugins_endpoint']
app.get("/api/v1/plugins/discover")(discover_plugins_endpoint)


get_development_sources = _plugin_governance_handlers['get_development_sources']
app.get("/api/v1/plugins/{plugin_id}/development-sources")(get_development_sources)

get_public_services = _plugin_governance_handlers["get_public_services"]
app.get("/api/v1/plugins/{plugin_id}/services")(get_public_services)


unified_plugins_endpoint = _plugin_governance_handlers['unified_plugins_endpoint']
app.get("/api/v1/plugins/unified")(unified_plugins_endpoint)
app.post("/api/v1/plugin-governance/assets/{plugin_id}/checks")(_plugin_governance_handlers["governance_asset_check"])
app.get("/api/v1/plugin-governance/network")(_plugin_governance_handlers["governance_network"])

from .api.localization_coverage import create_handler as _create_localization_coverage_handler
app.get('/api/v1/plugin-governance/localization/coverage')(
    _create_localization_coverage_handler(lambda: hosting_get_host(), require_permission))


register_plugin = _plugin_governance_handlers['register_plugin']
app.post("/api/v1/plugins/register", response_model=Resource, status_code=201)(register_plugin)


# ---------- 会话（对话历史 · DSH 式：标题 + 状态 + 改名/分支） ----------

ConversationCreateRequest = _request_models.ConversationCreateRequest


ConversationRenameRequest = _request_models.ConversationRenameRequest


_heal_stale_thinking = _conversation_context_handlers['_heal_stale_thinking']


_own_conversation = _conversation_context_handlers['_own_conversation']


from .api import conversation_history as conversation_history_api
from .api import dialogue_profiles as dialogue_profiles_api

_dialogue_profile_handlers = dialogue_profiles_api.create_handlers(
    freeze_locale_context=_freeze_call_locale,
    get_host=hosting_get_host,
    get_current_account=get_current_account,
    get_conv_store=lambda: conv_store,
    own_conversation=lambda *args, **kwargs: _own_conversation(*args, **kwargs),
    hosting_call=lambda *args, **kwargs: hosting_call(*args, **kwargs),
    principal_from=lambda *args, **kwargs: principal_from(*args, **kwargs),
    profile_access=_professional_profile_access,
    professional_tools=lambda acct, cid: _execution_mode_snapshot_for(acct, cid)["allowed_tool_names"],
)
app.get("/api/v1/dialogue-profiles")(_dialogue_profile_handlers["list_profiles"])
app.post("/api/v1/dialogue-profiles/{profile_id}/recover-work")(
    _dialogue_profile_handlers["recover_work"])
app.post("/api/v1/conversations/{cid}/professional-invoke")(
    _dialogue_profile_handlers["professional_invoke"])

_conversation_history_handlers = conversation_history_api.create_handlers(
    _heal_stale_thinking=lambda *args, **kwargs: _heal_stale_thinking(*args, **kwargs),
    _own_conversation=lambda *args, **kwargs: _own_conversation(*args, **kwargs),
    get_context_config_store=lambda: context_config_store,
    get_conv_store=lambda: conv_store,
    get_file_store=lambda: file_store,
    get_current_account=get_current_account,
    get_memory_store=lambda: memory_store,
    require_permission=require_permission,
    get_audit_store=lambda: audit_store,
    resolve_dialogue_profile=_dialogue_profile_handlers["resolve_for_create"],
)

create_conversation = _conversation_history_handlers['create_conversation']
app.post("/api/v1/conversations", status_code=201)(create_conversation)

from .composer_prediction import create_handlers as _create_composer_prediction_handlers
_composer_prediction_handlers = _create_composer_prediction_handlers(
    get_current_account=get_current_account,
    own_conversation=lambda cid, acct: _own_conversation(cid, acct),
    get_store=lambda: conv_store,
    get_runtime=lambda: runtime,
)
app.post('/api/v1/conversations/{cid}/composer-prediction')(_composer_prediction_handlers['predict'])
app.post('/api/v1/conversations/{cid}/composer-prediction/events')(_composer_prediction_handlers['event'])


delete_conversation = _conversation_history_handlers['delete_conversation']
app.delete("/api/v1/conversations/{cid}")(delete_conversation)


mark_conversation_read = _conversation_history_handlers['mark_conversation_read']
app.post("/api/v1/conversations/{cid}/read")(mark_conversation_read)


ConversationRunControl = _request_models.ConversationRunControl


get_conversation_run = _conversation_history_handlers['get_conversation_run']
app.get("/api/v1/conversation-runs/{rid}")(get_conversation_run)


control_conversation_run = _conversation_history_handlers['control_conversation_run']
app.post("/api/v1/conversation-runs/{rid}/control")(control_conversation_run)


app.post("/api/v1/conversation-runs/{rid}/interactions/{request_id}/preview")(_conversation_history_handlers['preview_conversation_client_action'])
app.post("/api/v1/conversation-runs/{rid}/interactions/{request_id}/claim")(_conversation_history_handlers['claim_conversation_client_action'])
answer_conversation_interaction = _conversation_history_handlers['answer_conversation_interaction']
app.post("/api/v1/conversation-runs/{rid}/interactions/{request_id}/answer")(answer_conversation_interaction)

resume_conversation_interaction_answer = _conversation_history_handlers['resume_conversation_interaction_answer']
app.post("/api/v1/conversation-runs/{rid}/interactions/{request_id}/resume-answer")(resume_conversation_interaction_answer)


list_conversations = _conversation_history_handlers['list_conversations']
app.get("/api/v1/conversations")(list_conversations)


list_conversations_page = _conversation_history_handlers['list_conversations_page']
app.get("/api/v1/conversations/page")(list_conversations_page)


pin_conversation = _conversation_history_handlers['pin_conversation']
app.post("/api/v1/conversations/{cid}/pin")(pin_conversation)


mark_conversation_unread = _conversation_history_handlers['mark_conversation_unread']
app.post("/api/v1/conversations/{cid}/unread")(mark_conversation_unread)


get_conversation = _conversation_history_handlers['get_conversation']
app.get("/api/v1/conversations/{cid}")(get_conversation)


rename_conversation = _conversation_history_handlers['rename_conversation']
app.patch("/api/v1/conversations/{cid}")(rename_conversation)


fork_conversation = _conversation_history_handlers['fork_conversation']
app.post("/api/v1/conversations/{cid}/fork")(fork_conversation)


ConversationArchiveRequest = _request_models.ConversationArchiveRequest


ConversationProjectRequest = _request_models.ConversationProjectRequest


ProjectCreateRequest = _request_models.ProjectCreateRequest


archive_conversation = _conversation_history_handlers['archive_conversation']
app.post("/api/v1/conversations/{cid}/archive")(archive_conversation)


set_conversation_project = _conversation_history_handlers['set_conversation_project']
app.post("/api/v1/conversations/{cid}/project")(set_conversation_project)


MoveToProjectRequest = _request_models.MoveToProjectRequest


move_conversation_to_project = _conversation_history_handlers['move_conversation_to_project']
app.put("/api/v1/conversations/{cid}/move-to-project")(move_conversation_to_project)


list_projects = _conversation_history_handlers['list_projects']
app.get("/api/v1/projects")(list_projects)


create_project = _conversation_history_handlers['create_project']
app.post("/api/v1/projects", status_code=201)(create_project)


repair_project_folder = _conversation_history_handlers['repair_project_folder']
app.patch("/api/v1/projects/{pid}/folder")(repair_project_folder)


purge_project = _conversation_history_handlers['purge_project']
app.post("/api/v1/projects/{pid}/purge")(purge_project)


from . import conversation_shares as conversation_shares_api
_conversation_share_handlers = conversation_shares_api.create_handlers(
    get_share_store=lambda: conversation_share_store,
    get_conv_store=lambda: conv_store,
    get_file_store=lambda: file_store,
    get_tenant_store=lambda: tenant_store,
    get_audit_store=lambda: audit_store,
    get_current_account=get_current_account,
    get_host=hosting_get_host,
    principal_from=principal_from,
)
share_conversation = _conversation_share_handlers["share_conversation"]
app.post("/api/v1/conversations/{cid}/share")(share_conversation)
get_shared_conversation = _conversation_share_handlers["get_shared_conversation"]
app.get("/api/v1/conversation-shares/{share_id}")(get_shared_conversation)

from . import auth_recovery as auth_recovery_api
_auth_recovery_handlers = auth_recovery_api.create_handlers(
    get_recovery_store=lambda: auth_recovery_store,
    get_tenant_store=lambda: tenant_store,
    get_audit_store=lambda: audit_store,
    get_current_account=get_current_account,
    get_host=hosting_get_host,
    principal_from=principal_from,
)
app.post("/api/v1/auth/recovery/accept")(_auth_recovery_handlers["accept_recovery"])
app.post("/api/v1/auth/recovery/request", status_code=202)(
    _auth_recovery_handlers["submit_public_recovery"]
)


conversation_insight = _conversation_history_handlers['conversation_insight']
app.get("/api/v1/conversations/{cid}/insight")(conversation_insight)


ConversationModelRequest = _request_models.ConversationModelRequest


set_conversation_model = _conversation_history_handlers['set_conversation_model']
app.post("/api/v1/conversations/{cid}/model")(set_conversation_model)


ConversationFeedbackRequest = _request_models.ConversationFeedbackRequest


add_conversation_feedback = _conversation_history_handlers['add_conversation_feedback']
app.post("/api/v1/conversations/{cid}/feedback")(add_conversation_feedback)


list_conversation_feedback = _conversation_history_handlers['list_conversation_feedback']
app.get("/api/v1/conversations/{cid}/feedback")(list_conversation_feedback)

from .api.interaction_archives import mount_interaction_archive
mount_interaction_archive(app, get_store=lambda: conv_store, get_current_account=get_current_account)


# ---------- 后台自动调度线程（§13 轻工作台：定时执行到期任务 + 存储定期清理） ----------
_scheduler_loop = _task_execution_handlers['_scheduler_loop']


_scheduler_thread = None
if os.environ.get("DSH_PAUSE_BACKGROUND") != "1":
    _scheduler_thread = threading.Thread(target=_scheduler_loop, daemon=True)
    _scheduler_thread.start()


# ---------- 对话日志（对话长期功能：记录全链路 + 分级别总结提炼） ----------

from .api import operation_reports as operation_reports_api

_operation_reports_handlers = operation_reports_api.create_handlers(
    _capability_calls_stats=lambda *args, **kwargs: _capability_calls_stats(*args, **kwargs),
    _own_conversation=lambda *args, **kwargs: _own_conversation(*args, **kwargs),
    _user_usage_stats=lambda *args, **kwargs: _user_usage_stats(*args, **kwargs),
    get_audit_store=lambda: audit_store,
    get_chat_log_store=lambda: chat_log_store,
    get_current_account=get_current_account,
    get_llm_usage_store=lambda: llm_usage_store,
    require_permission=require_permission,
)

conversation_traces = _operation_reports_handlers['conversation_traces']
app.get("/api/v1/chat/traces/{cid}")(conversation_traces)


chat_logs_summary = _operation_reports_handlers['chat_logs_summary']
app.get("/api/v1/chat/logs/summary")(chat_logs_summary)


# ---------- 能力调用统计（后台概览 · 统计框架） ----------

from .services import operation_aggregation as operation_aggregation_api
from .service_providers.record import deployed_projections

_operation_aggregation_handlers = operation_aggregation_api.create_handlers(
    _call__agg_daily=lambda *args, **kwargs: _agg_daily(*args, **kwargs),
    _call__beijing_day=lambda *args, **kwargs: _beijing_day(*args, **kwargs),
    get_operation_projections=lambda: deployed_projections(store.db_path, workspace_root=workspace_root(), approved_manifests=hosting_get_host().manifests, deployment_state=hosting_get_host().services.get('_deployment_state')),
    get_store=lambda: store,
    get_task_store=lambda: task_store,
    get_tool_store=lambda: tool_store,
)

_beijing_day = _operation_aggregation_handlers['_beijing_day']


_agg_daily = _operation_aggregation_handlers['_agg_daily']




_capability_calls_stats = _operation_aggregation_handlers['_capability_calls_stats']


_user_usage_stats = _operation_aggregation_handlers['_user_usage_stats']


capability_calls_stats = _operation_reports_handlers['capability_calls_stats']
app.get("/api/v1/stats/capability-calls")(capability_calls_stats)


operations_stats = _operation_reports_handlers['operations_stats']
app.get("/api/v1/stats/operations")(operations_stats)


# ---------- 资料库目录（文件夹 CRUD） ----------

from .api import library_folders as folder_api

FolderCreateRequest = folder_api.FolderCreateRequest
FolderRenameRequest = folder_api.FolderRenameRequest
FolderShareRequest = folder_api.FolderShareRequest


_own_folder = _library_support_handlers['_own_folder']


_folder_handlers = folder_api.create_handlers(
    lambda: file_store, get_current_account, lambda *args, **kwargs: _own_folder(*args, **kwargs),
    get_conv_store=lambda: conv_store,
)
app.get("/api/v1/folders")(_folder_handlers["list_folders"])
app.post("/api/v1/folders", status_code=201)(_folder_handlers["create_folder"])
app.patch("/api/v1/folders/{fid}")(_folder_handlers["rename_folder"])
app.patch("/api/v1/folders/{fid}/share")(_folder_handlers["set_folder_shared"])
app.delete("/api/v1/folders/{fid}")(_folder_handlers["delete_folder"])


_extract_json_object = _library_support_handlers['_extract_json_object']


from .api import library_recommend as library_recommend_api
_library_recommend_handlers = library_recommend_api.create_handlers(
    lambda: file_store,
    lambda: runtime,
    get_current_account,
    lambda *a, **k: _extract_json_object(*a, **k)
)

recommend_organize = _library_recommend_handlers['recommend_organize']
app.post("/api/v1/library/recommend-organize")(recommend_organize)


fork_conversation_at = _conversation_history_handlers['fork_conversation_at']
app.post("/api/v1/conversations/{cid}/fork-at/{mid}")(fork_conversation_at)


ProjectRenameRequest = _request_models.ProjectRenameRequest


rename_project = _conversation_history_handlers['rename_project']
app.patch("/api/v1/projects/{pid}")(rename_project)


delete_project = _conversation_history_handlers['delete_project']
app.delete("/api/v1/projects/{pid}")(delete_project)


list_deleted_projects = _conversation_history_handlers['list_deleted_projects']
app.get("/api/v1/projects/deleted")(list_deleted_projects)


cleanup_projects = _conversation_history_handlers['cleanup_projects']
app.post("/api/v1/projects/cleanup")(cleanup_projects)


from .api import asset_discovery as asset_discovery_api

_asset_discovery_handlers = asset_discovery_api.create_handlers(
    get_current_account=get_current_account,
    get_store=lambda: store,
)

list_skills = _asset_discovery_handlers['list_skills']
app.get("/api/v1/skills")(list_skills)


delete_capability = _capability_admin_handlers['delete_capability']
app.delete("/api/v1/capabilities/{cap_id}")(delete_capability)




set_capability_category = _capability_admin_handlers['set_capability_category']
app.patch("/api/v1/capabilities/{cap_id}/category")(set_capability_category)






set_capability_tags = _capability_admin_handlers['set_capability_tags']
app.patch("/api/v1/capabilities/{cap_id}/tags")(set_capability_tags)


set_capability_icon = _capability_admin_handlers['set_capability_icon']
app.patch("/api/v1/capabilities/{cap_id}/icon")(set_capability_icon)




rename_capability = _capability_admin_handlers['rename_capability']
app.patch("/api/v1/capabilities/{cap_id}/name", response_model=Capability)(rename_capability)




archive_capability = _capability_admin_handlers['archive_capability']
app.post("/api/v1/capabilities/{cap_id}/archive", response_model=Capability)(archive_capability)




set_capability_mount = _capability_admin_handlers['set_capability_mount']
app.patch("/api/v1/capabilities/{cap_id}/mount", response_model=Capability)(set_capability_mount)




set_capability_expiry = _capability_admin_handlers['set_capability_expiry']
app.patch("/api/v1/capabilities/{cap_id}/expiry", response_model=Capability)(set_capability_expiry)




set_capability_status = _capability_admin_handlers['set_capability_status']
app.patch("/api/v1/capabilities/{cap_id}/status", response_model=Capability)(set_capability_status)


# ---------- 能力分类（可维护 + 拖拽排序） ----------
from .api.asset_categories import create_handlers as _create_asset_categories_handlers
from .api import asset_categories as _asset_categories_models
CategoryCreateRequest = _asset_categories_models.CategoryCreateRequest
CategoryRenameRequest = _asset_categories_models.CategoryRenameRequest
CategoryReorderRequest = _asset_categories_models.CategoryReorderRequest
_asset_categories_handlers = _create_asset_categories_handlers(
    get_store=lambda: store,
    get_resource_store=lambda: resource_store,
    get_plugin_store=lambda: plugin_store,
    require_permission=require_permission,
)







list_categories = _asset_categories_handlers['list_categories']
app.get("/api/v1/capability-categories")(list_categories)


create_category = _asset_categories_handlers['create_category']
app.post("/api/v1/capability-categories", status_code=201)(create_category)


rename_category = _asset_categories_handlers['rename_category']
app.patch("/api/v1/capability-categories/{name}")(rename_category)


delete_category = _asset_categories_handlers['delete_category']
app.delete("/api/v1/capability-categories/{name}")(delete_category)


reorder_categories = _asset_categories_handlers['reorder_categories']
app.post("/api/v1/capability-categories/reorder")(reorder_categories)


# ---------- 资源分类（决定账 #16 对齐能力分类：可增删改名 + 排序） ----------

list_resource_categories = _asset_categories_handlers['list_resource_categories']
app.get("/api/v1/resource-categories")(list_resource_categories)


create_resource_category = _asset_categories_handlers['create_resource_category']
app.post("/api/v1/resource-categories", status_code=201)(create_resource_category)


rename_resource_category = _asset_categories_handlers['rename_resource_category']
app.patch("/api/v1/resource-categories/{name}")(rename_resource_category)


delete_resource_category = _asset_categories_handlers['delete_resource_category']
app.delete("/api/v1/resource-categories/{name}")(delete_resource_category)


reorder_resource_categories = _asset_categories_handlers['reorder_resource_categories']
app.post("/api/v1/resource-categories/reorder")(reorder_resource_categories)


# ---------- 统一插件分类（决定账 #41：能力/资源/工具/任务统一插件分类管理） ----------

list_plugin_categories = _asset_categories_handlers['list_plugin_categories']
app.get("/api/v1/plugin-categories")(list_plugin_categories)


create_plugin_category = _asset_categories_handlers['create_plugin_category']
app.post("/api/v1/plugin-categories", status_code=201)(create_plugin_category)


rename_plugin_category = _asset_categories_handlers['rename_plugin_category']
app.patch("/api/v1/plugin-categories/{name}")(rename_plugin_category)


delete_plugin_category = _asset_categories_handlers['delete_plugin_category']
app.delete("/api/v1/plugin-categories/{name}")(delete_plugin_category)


reorder_plugin_categories = _asset_categories_handlers['reorder_plugin_categories']
app.post("/api/v1/plugin-categories/reorder")(reorder_plugin_categories)


# ---------- 统一插件元数据（分类/标签/图标，能力/资源/工具统一，决定账 #41） ----------

PluginMetaRequest = plugin_governance_api.PluginMetaRequest


set_plugin_meta = _plugin_governance_handlers['set_plugin_meta']
app.patch("/api/v1/plugins/{plugin_id}/meta")(set_plugin_meta)


# ---------- 插件删除 / 回收站 / 彻底删除（决定账 #41） ----------

_plugin_kind_of = _asset_support_handlers['_plugin_kind_of']


archive_plugin = _plugin_governance_handlers['archive_plugin']
app.post("/api/v1/plugins/{plugin_id}/archive")(archive_plugin)


restore_plugin = _plugin_governance_handlers['restore_plugin']
app.post("/api/v1/plugins/{plugin_id}/restore")(restore_plugin)


from .api import plugin_maintenance as plugin_maintenance_api
_plugin_maintenance_handlers = plugin_maintenance_api.create_handlers(
    lambda: store,
    lambda: resource_store,
    lambda: tool_store,
    lambda: plugin_store,
    require_permission,
    lambda *a, **k: _plugin_kind_of(*a, **k),
    lambda *a, **k: read_plugin_meta(*a, **k),
    lambda *a, **k: plugin_code_dir(*a, **k),
    lambda: workspace_root() / "plugins",
    lambda: audit_store,
)

delete_plugin = _plugin_maintenance_handlers['delete_plugin']
app.delete("/api/v1/plugins/{plugin_id}")(delete_plugin)


PluginReorderRequest = plugin_governance_api.PluginReorderRequest


reorder_plugins = _plugin_governance_handlers['reorder_plugins']
app.post("/api/v1/plugins/reorder")(reorder_plugins)


# ---------- S4 门禁：pytest 测试门（N5 负证） ----------

plugin_test_gate = _plugin_maintenance_handlers['plugin_test_gate']
app.post("/api/v1/plugins/{plugin_id}/test-gate")(plugin_test_gate)

def _require_plugin_test_gate(plugin_id: str, acct: dict):
    result = plugin_test_gate(plugin_id, acct)
    if result.get("gate") != "pass":
        raise HTTPException(status_code=409, detail={"message": "插件测试未通过，未登记或发布", "test_gate": result})
    return result


# ---------- 能力：分类内拖拽排序 + 使用统计/修改汇总 ----------


reorder_capabilities = _capability_admin_handlers['reorder_capabilities']
app.post("/api/v1/capabilities/reorder")(reorder_capabilities)


from .api import capability_instances as capability_instances_api

_capability_instances_handlers = capability_instances_api.create_handlers(
    freeze_locale_context=lambda account: freeze_locale_context(account),
    get_audit_store=lambda: audit_store,
    compute_conflicts=lambda *args, **kwargs: compute_conflicts(*args, **kwargs),
    compute_metrics=lambda *args, **kwargs: compute_metrics(*args, **kwargs),
    config_only_specs=lambda *args, **kwargs: config_only_specs(*args, **kwargs),
    get_dialogue_store=lambda: dialogue_store,
    effective_config=lambda *args, **kwargs: effective_config(*args, **kwargs),
    expand_attachments=lambda *args, **kwargs: expand_attachments(*args, **kwargs),
    get_file_store=lambda: file_store,
    get_current_account=get_current_account,
    parse_edit_intent=lambda *args, **kwargs: parse_edit_intent(*args, **kwargs),
    require_permission=require_permission,
    get_resource_store=lambda: resource_store,
    get_runtime=lambda: runtime,
    spec_diff=lambda *args, **kwargs: spec_diff(*args, **kwargs),
    get_store=lambda: store,
)

capability_stats = _capability_instances_handlers['capability_stats']
app.get("/api/v1/capabilities/{cap_id}/stats")(capability_stats)


# ---------- 前台实例（§21.9 个人尝试 / 前台分支） ----------
InstanceCreateRequest = _request_models.InstanceCreateRequest


InstanceUpdateRequest = _request_models.InstanceUpdateRequest


create_capability_instance = _capability_instances_handlers['create_capability_instance']
app.post("/api/v1/capabilities/{cap_id}/instances", response_model=CapabilityInstance, status_code=201)(create_capability_instance)


list_capability_instances = _capability_instances_handlers['list_capability_instances']
app.get("/api/v1/capabilities/{cap_id}/instances", response_model=list[CapabilityInstance])(list_capability_instances)


update_capability_instance = _capability_instances_handlers['update_capability_instance']
app.patch("/api/v1/instances/{instance_id}", response_model=CapabilityInstance)(update_capability_instance)


# ---------- 演算 + 冲突检测（§25：发布前历史回放 / 新旧差异 / 冲突列明） ----------
deduce_capability = _capability_instances_handlers['deduce_capability']
app.get("/api/v1/capabilities/{cap_id}/deduce")(deduce_capability)


# ---------- 受控对话：LLM 意图（§25 护栏；复用 DshRuntime；决定账 #19 agent 模式） ----------
IntentRequest = _request_models.IntentRequest


_apply_capability_patch = _asset_support_handlers['_apply_capability_patch']


_analyze_feedback = _asset_support_handlers['_analyze_feedback']


capability_edit_intent = _capability_instances_handlers['capability_edit_intent']
app.post("/api/v1/capabilities/{cap_id}/intent")(capability_edit_intent)


DialoguePluginConfigRequest = _request_models.DialoguePluginConfigRequest


list_dialogue_plugins = _capability_instances_handlers['list_dialogue_plugins']
app.get("/api/v1/dialogue-plugins")(list_dialogue_plugins)


update_dialogue_plugin_config = _capability_instances_handlers['update_dialogue_plugin_config']
app.put("/api/v1/dialogue-plugins/{plugin_type}/config")(update_dialogue_plugin_config)


# ---------- 产品级设置（模型 API key 等） ----------
# 未配置时主应用/插件都回退开发机 key（本地验证用）；每个插件可独立切小模型。
PRODUCT_CONFIG_PATH = _compat_store.DATA_DIR / "settings.json"


_read_product_config = _configuration_support_handlers['_read_product_config']


_write_product_config = _configuration_support_handlers['_write_product_config']


_mask_key = _configuration_support_handlers['_mask_key']




# 集中模型 API 的消费方（决定账：需要 LLM 的插件统一继承主模型 key，不各自填 key）。
# 只读注册清单，供「集中 API」页展示「哪些插件从这里获取模型」。
LLM_CONSUMERS = [
    ("guardrail", "安全确认"),
    ("style", "回复风格"),
    ("memory", "上下文与记忆"),
]


ModelSettingsRequest = _request_models.ModelSettingsRequest


_entry_view = _configuration_support_handlers['_entry_view']


# 集中模型 API 的消费方（决定账：需要 LLM 的插件统一继承主模型 key，不各自填 key）。
# 只读注册清单，供「集中 API」页展示「哪些插件从这里获取模型」。
LLM_CONSUMERS = [
    ("guardrail", "安全确认"),
    ("style", "回复风格"),
    ("memory", "上下文与记忆"),
]


from .api import model_configuration as model_configuration_api

_model_configuration_handlers = model_configuration_api.create_handlers(
    get_LLM_CONSUMERS=lambda: LLM_CONSUMERS,
    _entry_view=lambda *args, **kwargs: _entry_view(*args, **kwargs),
    _mask_key=lambda *args, **kwargs: _mask_key(*args, **kwargs),
    _read_credentials=lambda *args, **kwargs: _read_credentials(*args, **kwargs),
    _require_config_write_tenant=lambda *args, **kwargs: _require_config_write_tenant(*args, **kwargs),
    get_credential_store=lambda: credential_store,
    get_current_account=get_current_account,
    get_llm_usage_store=lambda: llm_usage_store,
    run_model_verification=getattr(runtime, 'verify_model', None),
    get_model_verification_supported=lambda: bool(getattr(runtime, 'model_selection_supported', lambda: False)()),
    get_model_selection_supported=lambda: bool(_conversation_execution_handlers.get('model_selection_supported', lambda: False)()) and bool(getattr(runtime, 'model_selection_supported', lambda: False)()),
    require_permission=require_permission,
    get_model_rules=lambda acct:hosting_get_host().services['model_selection_rules'],
)

from .api import model_catalog as model_catalog_api
from .model_catalog import catalog_store as _model_catalog_store

def get_model_catalog_store(acct):
    from dsh_plugin_runtime.adapters import principal_from_account
    return _model_catalog_store(rules=hosting_get_host().services['model_selection_rules'],principal=principal_from_account(acct))

_model_catalog_handlers = model_catalog_api.create_handlers(
    get_catalog_store=get_model_catalog_store,
    require_permission=require_permission,
)
app.get("/api/v1/settings/model/catalog")(_model_catalog_handlers['get_catalog'])
app.put("/api/v1/settings/model/catalog")(_model_catalog_handlers['put_catalog'])

from .api import central_model_configuration as central_model_configuration_api
from .model_template_catalog import snapshot_from_host as _model_template_snapshot
from .service_providers.config_supply import _legacy_asr_load
from types import SimpleNamespace as _ModelPrincipal
_central_model_handlers = central_model_configuration_api.create_handlers(
    get_credential_store=lambda: credential_store,
    get_catalog_store=get_model_catalog_store,
    get_current_account=get_current_account,
    require_config_write_tenant=_require_config_write_tenant,
    get_legacy_asr_config=lambda tenant: _legacy_asr_load(credential_store.db_path)(_ModelPrincipal(tenant_id=tenant)),
    get_model_selection_supported=lambda: bool(_conversation_execution_handlers.get('model_selection_supported', lambda: False)()) and bool(getattr(runtime, 'model_selection_supported', lambda: False)()),
    get_host_model_service=get_host_model_service,
    get_template_snapshot=lambda **kw: _model_template_snapshot(hosting_get_host(), **kw),
)
app.get('/api/v1/settings/model/connections')(_central_model_handlers['get_model_connections'])
app.put('/api/v1/settings/model/connections')(_central_model_handlers['put_model_connections'])
app.get('/api/v1/settings/model/asr')(_central_model_handlers['get_model_asr'])
app.put('/api/v1/settings/model/asr')(_central_model_handlers['put_model_asr'])
app.get('/api/v1/settings/model/ocr')(_central_model_handlers['get_model_ocr'])
app.put('/api/v1/settings/model/ocr')(_central_model_handlers['put_model_ocr'])
app.get('/api/v1/settings/model/available')(_central_model_handlers['get_available_models'])
from .api.special_models import create_handlers as _create_special_model_handlers
_special_model_handlers = _create_special_model_handlers(
    get_credential_store=lambda:credential_store,get_current_account=get_current_account,
    require_config_write_tenant=_require_config_write_tenant,
    get_legacy_asr_config=lambda tenant:_legacy_asr_load(credential_store.db_path)(_ModelPrincipal(tenant_id=tenant)),
    get_template_snapshot=lambda **kw: _model_template_snapshot(hosting_get_host(), **kw))
app.get('/api/v1/settings/model/special')(_special_model_handlers['get_special_models'])
app.put('/api/v1/settings/model/special/{record_id}')(_special_model_handlers['put_special_model'])
app.delete('/api/v1/settings/model/special/{record_id}')(_special_model_handlers['delete_special_model'])
app.post('/api/v1/settings/model/special/{record_id}/test')(_special_model_handlers['test_special_model'])
from .api.model_entries import create_handlers as _create_model_entry_handlers
_model_entry_handlers = _create_model_entry_handlers(
    get_credential_store=lambda:credential_store,get_catalog_store=get_model_catalog_store,
    get_current_account=get_current_account,require_config_write_tenant=_require_config_write_tenant,
    get_host_model_service=get_host_model_service)
app.post('/api/v1/settings/model/entries')(_model_entry_handlers['post_model_entries'])
app.get('/api/v1/settings/model/entries/{request_id}')(_model_entry_handlers['get_model_entry_result'])
app.get('/api/v1/settings/model/connections/{connection_id}/models')(_model_entry_handlers['get_connection_models'])




get_model_settings = _model_configuration_handlers['get_model_settings']
app.get("/api/v1/settings/model")(get_model_settings)


set_model_settings = _model_configuration_handlers['set_model_settings']
app.put("/api/v1/settings/model")(set_model_settings)


from .api import conversation_runtime_config as conversation_runtime_config_api
from .conversation_runtime_config import conversation_runtime_store
from .execution_mode_catalog import execution_mode_catalog


def native_agent_available():
    managed = getattr(app.state, 'plugin_runtime', None)
    return bool(managed and getattr(managed, 'phase', None) == 'running'
                and getattr(getattr(managed, 'sdk', None), 'pid', None) is not None)


def _execution_mode_snapshot_for(account, conversation_id, requested=None):
    import sys
    from .execution_mode_catalog import freeze_mode
    return freeze_mode(sys.modules[__name__], account, conversation_id, requested, include_runtime_values=True)


def _execution_mode_catalog_for(account, conversation_id=None):
    import sys
    return execution_mode_catalog(sys.modules[__name__], account, conversation_id)


def _execution_mode_selection_guard():
    from .conversation_runs import RunJournal
    return RunJournal(conv_store.db_path).admission_guard()


def _execution_mode_active_turn(conversation_id, account):
    from .conversation_runs import RunJournal
    return RunJournal(conv_store.db_path).turn_status(conversation_id)

_conversation_runtime_config_handlers = conversation_runtime_config_api.create_handlers(
    get_runtime_store=conversation_runtime_store,
    get_current_account=get_current_account,
    require_config_write_tenant=lambda *args, **kwargs: _require_config_write_tenant(*args, **kwargs),
    get_conv_store=lambda: conv_store,
    own_conversation=lambda cid, acct: _own_conversation(cid, acct),
    get_mode_catalog=_execution_mode_catalog_for,
    get_active_turn=_execution_mode_active_turn,
    get_selection_guard=_execution_mode_selection_guard,
)

get_conversation_runtime_config = _conversation_runtime_config_handlers['get_config']
app.get("/api/v1/admin/conversation-runtime-config")(get_conversation_runtime_config)

put_conversation_runtime_config = _conversation_runtime_config_handlers['put_config']
app.put("/api/v1/admin/conversation-runtime-config")(put_conversation_runtime_config)

get_conversation_execution_modes = _conversation_runtime_config_handlers['get_execution_modes']
app.get('/api/v1/conversation-execution-modes')(get_conversation_execution_modes)
put_conversation_execution_mode = _conversation_runtime_config_handlers['put_execution_mode']
app.put('/api/v1/conversations/{conversation_id}/execution-mode')(put_conversation_execution_mode)


app.get('/api/v1/settings/model/capacity')(_model_configuration_handlers['get_model_capacity'])
app.put('/api/v1/settings/model/capacity')(_model_configuration_handlers['set_model_capacity'])


get_model_usage = _model_configuration_handlers['get_model_usage']
app.get("/api/v1/settings/model/usage")(get_model_usage)

# Personal read projections are account-scoped even for administrators.
from .api import personal_settings as personal_settings_api
_personal_settings_handlers = personal_settings_api.create_handlers(
    get_current_account=get_current_account,
    get_usage_store=lambda: llm_usage_store,
    get_version=lambda: __version__,
    release_document=workspace_root() / 'docs/RELEASE.md',
    data_dir=(_data_root() if callable(globals().get('_data_root')) else None) or (workspace_root() / 'apps/server/data'),
)
app.get('/api/v1/me/compute-usage')(_personal_settings_handlers['usage'])
app.get('/api/v1/me/disk-capacity')(_personal_settings_handlers['disk'])
app.get('/api/v1/me/release-notes')(_personal_settings_handlers['updates'])

app.post("/api/v1/settings/model/verify")(_model_configuration_handlers["verify_model"])
app.get("/api/v1/settings/model/receipts")(_model_configuration_handlers["get_model_receipts"])
app.get("/api/v1/settings/model/costs")(_model_configuration_handlers["get_model_costs"])
app.get("/api/v1/settings/model/prices")(_model_configuration_handlers["get_model_prices"])
app.put("/api/v1/settings/model/prices")(_model_configuration_handlers["set_model_price"])


# ---------- 外部账号凭证（系统配置集中维护，如阿里云 AK/SK，短信/语音等资源共用）----------

_read_credentials = _configuration_support_handlers['_read_credentials']


_credential_for = _configuration_support_handlers['_credential_for']


get_credentials = _model_configuration_handlers['get_credentials']
app.get("/api/v1/settings/credentials")(get_credentials)


CredentialRequest = _request_models.CredentialRequest


set_credential = _model_configuration_handlers['set_credential']
app.put("/api/v1/settings/credentials/{provider}")(set_credential)


# ---------- 插件设置（租户级非密配置，如网页搜索 enabled/max_results；密钥走凭据 API）----------

from .plugin_settings import PluginSettingsService, PluginSettingsStore as _PluginSettingsStore
from .api import plugin_settings as _plugin_settings_api

_plugin_settings_store = _PluginSettingsStore()
_plugin_settings_service = PluginSettingsService(_plugin_settings_store, configuration_validator=tenant_configuration_validator(resource_store))
from .plugin_governance_display import mount_display_api
mount_display_api(app,get_store=lambda:_plugin_settings_store,get_assets=plugin_assets,get_current_account=get_current_account)

_plugin_settings_handlers = _plugin_settings_api.create_handlers(
    get_plugin_settings_service=lambda: _plugin_settings_service,
    get_current_account=get_current_account,
)

get_plugin_settings = _plugin_settings_handlers['get_plugin_settings']
app.get("/api/v1/plugins/{plugin_id}/settings")(get_plugin_settings)

put_plugin_settings = _plugin_settings_handlers['put_plugin_settings']
app.put("/api/v1/plugins/{plugin_id}/settings")(put_plugin_settings)


# ---------- 用户工作台快捷入口（决定账 #29：工作台 = 用户自定义能力快捷入口） ----------

from .api import workbench as workbench_api

WorkbenchAddRequest = workbench_api.WorkbenchAddRequest


_tool_available = _asset_support_handlers['_tool_available']


get_asset_usage = _asset_discovery_handlers['get_asset_usage']
app.get("/api/v1/assets/{asset_type}/{asset_id}/usage")(get_asset_usage)


list_tools = _plugin_governance_handlers['list_tools']
app.get("/api/v1/tools")(list_tools)


ToolStatusRequest = plugin_governance_api.ToolStatusRequest


set_tool_status = _plugin_governance_handlers['set_tool_status']
app.put("/api/v1/tools/{tool_id}/status")(set_tool_status)


_workbench_handlers = workbench_api.create_handlers(
    lambda: hosting_get_host(), lambda: tool_store,
    get_current_account, lambda tool: _tool_available(tool),
    get_resource_store=lambda: resource_store,
    get_host=lambda: hosting_get_host(),
    get_display_store=lambda: _plugin_settings_store,
)
app.get("/api/v1/workbench")(_workbench_handlers["list_workbench"])
app.post("/api/v1/workbench", status_code=201)(_workbench_handlers["add_workbench"])
app.delete("/api/v1/workbench/{tool_id}")(_workbench_handlers["remove_workbench"])


from .api import workbench_slots as workbench_slots_api
from .hosting import get_host as hosting_get_host

def _workbench_slot_allowed(plugin_id, metadata, acct):
    from .business_access import require_plugin_grant
    try:
        require_plugin_grant(acct, plugin_id, resource_store, tool_store, metadata)
    except HTTPException:
        return False
    return True


_workbench_slots_handlers = workbench_slots_api.create_handlers(
    get_host=lambda: hosting_get_host(),
    get_current_account=get_current_account,
    can_use=_workbench_slot_allowed,
)
app.get("/api/v1/me/workbench-slots")(_workbench_slots_handlers["list_slots"])
app.get("/api/v1/me/ui-actions")(_workbench_slots_handlers["list_actions"])












# ---------- 数据库安全闸门（S3 · 决定账 #46） ----------
# SQL 网关是唯一查库入口；所有 db_connection / db_grant 操作需 platform:admin


DbConnectionCreateRequest = _request_models.DbConnectionCreateRequest


DbGrantRequest = _request_models.DbGrantRequest


SqlExecuteRequest = _request_models.SqlExecuteRequest


from .api import database_access as database_access_api

_database_access_handlers = database_access_api.create_handlers(
    get_audit_store=lambda: audit_store,
    get_db_connection_store=lambda: db_connection_store,
    get_current_account=get_current_account,
    principal_from=lambda *args, **kwargs: principal_from(*args, **kwargs),
    require_permission=require_permission,
)

list_db_connections = _database_access_handlers['list_db_connections']
app.get("/api/v1/db-connections")(list_db_connections)


create_db_connection = _database_access_handlers['create_db_connection']
app.post("/api/v1/db-connections", status_code=201)(create_db_connection)


delete_db_connection = _database_access_handlers['delete_db_connection']
app.delete("/api/v1/db-connections/{conn_id}")(delete_db_connection)


create_db_grant = _database_access_handlers['create_db_grant']
app.post("/api/v1/db-grants")(create_db_grant)


sql_execute = _database_access_handlers['sql_execute']
app.post("/api/v1/sql/execute")(sql_execute)


# ---------- 记忆系统 API（Phase 1） ----------
# 依据：docs/02-设计/详细设计/用户记忆系统设计.md；架构基线 §8、§22.2–22.3。
# 多租户隔离：所有端点经 get_current_account 鉴权，按 acct["tenant_id"] 过滤。


MemorySaveRequest = _request_models.MemorySaveRequest


PersonalMemoryConfigRequest = _request_models.PersonalMemoryConfigRequest


MemoryRestoreRequest = _request_models.MemoryRestoreRequest


ProjectContextSaveRequest = _request_models.ProjectContextSaveRequest


ProjectDocumentCreateRequest = _request_models.ProjectDocumentCreateRequest


ProjectDocumentUpdateRequest = _request_models.ProjectDocumentUpdateRequest


get_user_memory = _memory_endpoints_handlers['get_user_memory']
app.get("/api/v1/memory")(get_user_memory)


_personal_memory_config = _memory_execution_handlers['_personal_memory_config']


get_personal_context_config = _memory_endpoints_handlers['get_personal_context_config']
app.get("/api/v1/settings/context-config")(get_personal_context_config)


set_personal_context_config = _memory_endpoints_handlers['set_personal_context_config']
app.put("/api/v1/settings/context-config")(set_personal_context_config)


@app.post("/api/v1/me/memory/organize")
def organize_personal_memory(acct: dict = Depends(require_permission("memory:read"))):
    """Submit the current account to the existing native learning scheduler."""
    worker = native_memory_background
    if worker is None or not callable(getattr(worker, "request_run", None)):
        return {"accepted": False, "reason": "unavailable"}
    try:
        current = _effective_memory_config(acct['account_id'], acct['tenant_id'])
    except Exception:
        return {"accepted": False, "reason": "unavailable"}
    if current.get('memory_enabled') is not True or current.get('memory_auto_capture') is not True:
        return {"accepted": False, "reason": "disabled"}
    return worker.request_run(acct)



save_user_memory = _memory_endpoints_handlers['save_user_memory']
app.put("/api/v1/memory")(save_user_memory)


get_memory_versions = _memory_endpoints_handlers['get_memory_versions']
app.get("/api/v1/memory/versions")(get_memory_versions)


restore_memory_version = _memory_endpoints_handlers['restore_memory_version']
app.post("/api/v1/memory/restore")(restore_memory_version)


export_memory = _memory_endpoints_handlers['export_memory']
app.get("/api/v1/memory/export")(export_memory)


MemoryCompressRequest = _request_models.MemoryCompressRequest


compress_memory = _memory_endpoints_handlers['compress_memory']
app.post("/api/v1/memory/compress")(compress_memory)


get_project_context = _memory_endpoints_handlers['get_project_context']
app.get("/api/v1/projects/{pid}/context")(get_project_context)


save_project_context = _memory_endpoints_handlers['save_project_context']
app.put("/api/v1/projects/{pid}/context")(save_project_context)


list_project_documents = _memory_endpoints_handlers['list_project_documents']
app.get("/api/v1/projects/{pid}/documents")(list_project_documents)


get_project_document = _memory_endpoints_handlers['get_project_document']
app.get("/api/v1/projects/documents/{did}")(get_project_document)


create_project_document = _memory_endpoints_handlers['create_project_document']
app.post("/api/v1/projects/{pid}/documents")(create_project_document)


update_project_document = _memory_endpoints_handlers['update_project_document']
app.put("/api/v1/projects/documents/{did}")(update_project_document)


delete_project_document = _memory_endpoints_handlers['delete_project_document']
app.delete("/api/v1/projects/documents/{did}")(delete_project_document)
# Memory functions extracted from worktree 659ad26
# Append to current main.py

_effective_memory_config = _memory_execution_handlers['_effective_memory_config']


_schedule_memory_capture = _memory_execution_handlers['_schedule_memory_capture']
# Native-only assembly keeps the legacy queue sealed; never start or replay it.
_memory_capture_worker = None




# Public plugin results must not enqueue the sealed legacy learning path.
app.state.hosted_operation_observer = None


_require_owned_memory = _memory_execution_handlers['_require_owned_memory']


clear_personal_memory = _memory_endpoints_handlers['clear_personal_memory']
app.post("/api/v1/memory/clear")(clear_personal_memory)


get_memory_proposal = _memory_endpoints_handlers['get_memory_proposal']
app.get("/api/v1/memory/proposal")(get_memory_proposal)


accept_memory_proposal = _memory_endpoints_handlers['accept_memory_proposal']
app.post("/api/v1/memory/proposal/accept")(accept_memory_proposal)


dismiss_memory_proposal = _memory_endpoints_handlers['dismiss_memory_proposal']
app.post("/api/v1/memory/proposal/dismiss")(dismiss_memory_proposal)


_require_memory_project = _memory_execution_handlers['_require_memory_project']
