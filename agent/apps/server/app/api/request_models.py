"""HTTP request schemas and shared exception types; no application initialization."""
from __future__ import annotations
from typing import Literal
from pydantic import BaseModel, StrictBool, StrictInt, StrictStr, ConfigDict, Field, PrivateAttr, model_validator
from ..models import CapabilitySpec, ResourceSpec
from ..store import PENDING

class LoginRequest(BaseModel):
    username: str
    password: str
    # None preserves legacy callers; False selects the finite short session.
    keep_login: StrictBool | None = None
    remember_days: StrictInt | None = Field(default=None, ge=1, le=30)


class AuthRecoveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    username: StrictStr = Field(min_length=1, max_length=128)
    tenant_code: StrictStr | None = Field(default=None, max_length=128)
    note: StrictStr = Field(default="", max_length=2000)
    request_id: StrictStr = Field(min_length=1, max_length=128)


class PublicAuthRecoveryRequest(BaseModel):
    """The anonymous login-page request accepts only recovery application fields."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    username: StrictStr = Field(min_length=1, max_length=128)
    tenant_code: StrictStr | None = Field(default=None, max_length=128)
    note: StrictStr = Field(default="", max_length=2000)
    request_id: StrictStr = Field(min_length=1, max_length=128)


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str


class ProfileRequest(BaseModel):
    name: str = ""
    phone: str = ""
    email: str = ""
    phone_confirmed: bool = False
    email_confirmed: bool = False


class DefineRequest(BaseModel):
    spec: CapabilitySpec
    status: str = PENDING


class UpdateRequest(BaseModel):
    spec: CapabilitySpec
    status: str = PENDING


class RunRequest(BaseModel):
    input: dict = {}
    tenant: str = "default"


class _TaskCancelled(Exception):
    """任务执行被停止请求取消。"""


class ResourceDefineRequest(BaseModel):
    spec: ResourceSpec
    status: str = PENDING


class ResourceQueryRequest(BaseModel):
    input: dict = {}
    tenant: str = "default"
    confirm: bool = False


class TaskToggleRequest(BaseModel):
    enabled: bool


class TaskTrialRequest(BaseModel):
    prompt: str | None = None
    refined_prompt: str | None = None
    capability_ids: list[str] | None = None
    project_id: str | None = None
    capability_id: str = ""
    input: dict = {}
    key_requirement: str | None = None   # None=未传字段，''=显式清空；区别于旧值回退


class RefinePromptRequest(BaseModel):
    prompt: str


class StorageControlRequest(BaseModel):
    library: dict = {}
    run_records: dict = {}


class ContextConfigRequest(BaseModel):
    context_window: int = 128000
    auto_compact_pct: int = 80
    auto_compact_enabled: bool = True
    history_rounds: int = 10
    auto_compact_min_msgs: int = 12
    # R12 闭环：记忆后台可写字段（租户级开关 + 各层注入限额）
    memory_enabled: StrictBool | None = None
    memory_auto_capture: StrictBool | None = None
    memory_tool_capture: StrictBool | None = None
    memory_first_guide: bool | None = None
    memory_capture_idle_seconds: StrictInt | None = Field(default=None, ge=1, le=2592000)
    memory_compress_threshold: int | None = None
    memory_custom_limit: int | None = None
    memory_style_limit: int | None = None
    memory_auto_limit: int | None = None
    memory_project_context_limit: int | None = None
    # 规则控制（决定账 #18）：各层积累规则提示词（可编辑文本）
    memory_rule_common: str | None = None
    memory_rule_priority: str | None = None
    memory_rule_auto: str | None = None
    memory_rule_style: str | None = None
    memory_rule_project: str | None = None
    memory_rule_custom: str | None = None
    memory_rule_guide: str | None = None


class AssetMountRequest(BaseModel):
    asset_type: str  # 'capability' | 'plugin' | 'resource'
    asset_id: str


class DevFeedbackRequest(BaseModel):
    answer: str
    description: str
    capability_id: str = ""   # 可选：反馈针对的能力（台账追溯用，不再自动改能力）
    conversation_id: str = ""  # 可选：所属会话（追溯用）
    context: str = ""          # 「2 轮对话」整理成的一条记录（前端提交时带）
    file_ids: list[str] = []   # 附件图片的文件 id（带证据找问题，2026-09-23）


class DevFeedbackMarkRequest(BaseModel):
    status: str = "done"  # done=已处理 / open=重新打开（待处理）
    note: str = ""        # 处理说明（可选）


class OrgCapabilitiesRequest(BaseModel):
    """组织分配能力（决定账 #52：组织 = 用户组，账号经 org 自动继承）。"""
    capabilities: list[str] = []  # 能力 id 列表


class OrgRightsRequest(BaseModel):
    """组织（权限组）统一分配三权（决定账 #59：能力 + 控制权限 + 数据权限）。"""
    capabilities: list[str] = []
    permissions: list[str] = []
    data_permissions: list[str] = []
    expected_revision: StrictStr | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class FileDefineRequest(BaseModel):
    name: str
    type: str
    size: str = ""
    source: str = ""
    tenant: str = "default"


class Selection(BaseModel):
    """显式选择（CC-02/08）：能力/资源按稳定 ID；会话指令按 plan-on/plan-off/goal/compact。label 仅展示，非可信依据。"""
    type: str = ""    # "command" | "capability" | "resource"
    id: str = ""      # 能力/资源稳定 ID；命令用 plan-on/plan-off/goal/compact
    label: str = ""   # 展示名（服务端一律按 id 校验，不接受客户端可信正文/版本/租户）
    submission_ref: StrictStr | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")


ExecutionModeId = Literal["dsh_native"]


class ConversationExecutionModeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    execution_mode: ExecutionModeId
    expected_revision: StrictInt = Field(ge=0)


class ExecutionModesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: list[ExecutionModeId]
    default_mode: ExecutionModeId


class ChatRequest(BaseModel):
    _has_model_control_line: bool = PrivateAttr(default=False)
    model_request_limit: StrictInt | None = Field(default=None, ge=1, le=3)
    client_device: Literal['desktop', 'mobile'] | None = None
    execution_mode: ExecutionModeId | None = None
    requested_model: StrictStr | None = Field(default=None, min_length=1, max_length=160)
    conversation_mode: Literal["standard", "quick"] | None = None  # 本轮覆盖，None跟随个人默认
    message: str
    tenant: str = "default"
    conversation_id: str | None = None
    project: str | None = None
    selection: Selection | None = None   # 显式选择（能力/资源/会话指令），优先于意图识别/名称猜测
    file_ids: list[str] = []             # 附件文件稳定 ID（本租户，CC-08）
    terminal_id: str | None = None       # Tab-local source marker; never an identity credential.
    control_token: str | None = None     # Per-turn secret used only by the originating tab's run controls.


    @model_validator(mode='after')
    def apply_run_model_restriction(self):
        # An explicit first-line user control, never instructions inside quoted material.
        from ..model_request_control import parse_request_limit_prefix
        body, self.model_request_limit = parse_request_limit_prefix(self.message, self.model_request_limit)
        self._has_model_control_line = self._has_model_control_line or body != self.message
        self.message = body
        return self


class CondenseRequest(BaseModel):
    text: str
    mode: Literal["faithful_cleanup"] | None = None
    conversation_id: str | None = None
    terminal_id: str | None = None


class GoalStatusRequest(BaseModel):
    status: str  # active | completed | blocked


class ThreeCatalogUnavailable(RuntimeError):
    """三目运行库不可用（缺失/为空）——显式失败转人工，绝不静默回退（决定账 #28）。"""


class ConversationCreateRequest(BaseModel):
    name: str = "新对话"
    tenant: str = "default"
    project: str | None = None
    dialogue_profile_id: str | None = None


class ConversationRenameRequest(BaseModel):
    name: str


class ConversationRunControl(BaseModel):
    action: str
    text: str = ""
    terminal_id: str | None = None
    control_token: str | None = None


class ConversationInteractionAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: StrictStr = Field(min_length=1, max_length=160)
    idempotency_key: StrictStr = Field(min_length=1, max_length=160)
    answer: dict
    terminal_id: StrictStr = Field(min_length=1, max_length=128)
    control_token: StrictStr = Field(min_length=1, max_length=256)


class ConversationClientActionClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: StrictStr = Field(min_length=1, max_length=160)
    terminal_id: StrictStr = Field(min_length=1, max_length=128)
    control_token: StrictStr = Field(min_length=1, max_length=256)


class ConversationInteractionAnswerResume(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: StrictStr = Field(min_length=1, max_length=160)
    expected_answer_revision: StrictInt = Field(ge=0)
    terminal_id: StrictStr = Field(pattern=r'^[0-9a-f]{32}$')
    control_token: StrictStr = Field(pattern=r'^[0-9a-f]{64}$')


class ConversationArchiveRequest(BaseModel):
    archived: bool = True


class ConversationPinRequest(BaseModel):
    pinned: StrictBool


class ConversationShareRequest(BaseModel):
    recipients: list[StrictStr] = Field(min_length=1, max_length=100)
    request_id: StrictStr = Field(min_length=1, max_length=128)
    note: StrictStr = Field(default="", max_length=1000)


class ConversationProjectRequest(BaseModel):
    project: str | None = None


class ProjectCreateRequest(BaseModel):
    name: str
    description: str = ""


class MoveToProjectRequest(BaseModel):
    project_id: str | None = None


class ConversationModelRequest(BaseModel):
    model: str | None = None


class ConversationFeedbackRequest(BaseModel):
    vote: str = "up"          # up | down
    comment: str = ""
    message_id: str = ""


class ProjectRenameRequest(BaseModel):
    name: str


class ProjectFolderRepairRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_folder_id: StrictStr = Field(max_length=128)
    folder_id: StrictStr = Field(min_length=1,max_length=128)


class InstanceCreateRequest(BaseModel):
    tenant_id: str = "default"


class InstanceUpdateRequest(BaseModel):
    local_spec: CapabilitySpec


class IntentRequest(BaseModel):
    message: str
    history: list[dict] | None = None


class DialoguePluginConfigRequest(BaseModel):
    config: dict


class ModelRuntimePolicyRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    connection_id: StrictStr = ''
    source_ref: StrictStr = Field(default='', max_length=160)
    source_revision: StrictStr = Field(default='', max_length=160)
    tenant_enabled: StrictBool = True
    allow_text: StrictBool = True
    allow_images: StrictBool = False
    context_budget: StrictInt | None = Field(default=None, gt=0)
    max_output: StrictInt | None = Field(default=None, gt=0)
    reasoning_effort: StrictStr | None = None
    managed: StrictBool = False

    @model_validator(mode='after')
    def explicit_model_source(self):
        if bool(self.source_ref) != bool(self.source_revision):
            raise ValueError('invalid_model_policy')
        if any(ord(c)<=32 or ord(c)==127 for value in (self.source_ref,self.source_revision) for c in value):
            raise ValueError('invalid_model_policy')
        if self.source_ref and (self.connection_id or not self.managed):
            raise ValueError('invalid_model_policy')
        return self


class ModelAliasRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    canonical_id: StrictStr = Field(min_length=1, max_length=160)
    source_ref: StrictStr = Field(min_length=1, max_length=160)
    source_revision: StrictStr = Field(min_length=1, max_length=160)
    version: StrictInt = Field(ge=1, le=1)


class ModelSettingsRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: StrictInt | None = Field(default=None, ge=0)
    expected_policy_revision: StrictInt | None = Field(default=None, ge=0)
    expected_connection_revision: StrictInt | None = Field(default=None, ge=0)
    model_policies: dict[StrictStr, ModelRuntimePolicyRequest] = Field(default_factory=dict)
    model_aliases: dict[StrictStr, ModelAliasRequest] = Field(default_factory=dict, max_length=64)
    model_api_key: str = ""
    model: str = ""
    selection_mode: Literal['default', 'purpose'] = 'default'
    purposes: dict[StrictStr, StrictStr] = Field(default_factory=dict)
    smart_routing: StrictBool = False
    connection_name: str = ""
    api_base: str = ""
    chat_models: dict[Literal['desktop', 'mobile'], StrictStr] = Field(default_factory=dict)
    plugin_model: StrictStr = ''


class ModelCapacityRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: StrictInt | None = Field(default=None, ge=0)
    conversation_limit: StrictInt = Field(ge=1, le=64)
    model_limit: StrictInt = Field(ge=1, le=64)
    queue_limit: StrictInt = Field(ge=0, le=256)
    queue_seconds: StrictInt = Field(ge=1, le=300)
    request_seconds: StrictInt = Field(default=180, ge=1, le=350)


class ModelVerificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requested_model: StrictStr | None = Field(default=None, min_length=1, max_length=160)
    purpose: StrictStr | None = Field(default=None, min_length=1, max_length=160)


class ConversationRuntimeConfigRequest(BaseModel):
    """智能会话运行配置写请求：只接受三个预算、高级收尾预留与 expected_revision。"""
    model_config = ConfigDict(extra='forbid')
    execution_modes: ExecutionModesConfig | None = None
    query_budget_s: StrictInt | None = Field(default=None, ge=30, le=350)
    text_budget_s: StrictInt | None = Field(default=None, ge=30, le=350)
    office_budget_s: StrictInt | None = Field(default=None, ge=30, le=350)
    final_reply_reserve_s: StrictInt | None = Field(default=None, ge=1, le=36)
    expected_revision: StrictInt


class CredentialRequest(BaseModel):
    name: str = ""
    access_key_id: str = ""
    access_key_secret: str = ""


class DbConnectionCreateRequest(BaseModel):
    name: str
    connection_type: str = "sqlite"
    host: str = ""
    port: int = 0
    database: str = ""
    username: str = ""
    password: str = ""
    owner_scope: Literal["platform", "tenant"] = "platform"
    tenant_id: str = ""


class DbGrantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: str
    grantee_scope: Literal["tenant", "account"] = "tenant"
    grantee_id: str = ""
    permissions: list[Literal["data:read", "data:export"]] = Field(default_factory=lambda: ["data:read"])
    tenant_id: str = ""

    table_whitelist: list[StrictStr] | None = None
    column_whitelist: dict[StrictStr, list[StrictStr]] | None = None


class SqlExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: StrictStr = Field(min_length=1, max_length=200)
    sql: StrictStr = Field(min_length=1, max_length=60000)
    params: dict = Field(default_factory=dict)
    limit: StrictInt = Field(default=1000, ge=1, le=1000)
    timeout: float = Field(default=30, gt=0, le=30)
    purpose: StrictStr = Field(default="查询", min_length=1, max_length=1000)
    export_mode: StrictBool = False


class ConversationSettingsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["standard", "quick"]
    expected_version: StrictInt = Field(ge=0)
    missing_information: Literal["ask", "partial"] | None = None
    writing_style: StrictStr | None = Field(default=None, max_length=12000)
    expected_style_version: StrictStr | None = Field(default=None, max_length=200)


class ConversationTrialRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    msg: StrictStr = Field(min_length=1, max_length=12000)
    mode: Literal["standard", "quick"]
    writing_style: StrictStr = Field(max_length=12000)
    missing_information: Literal["ask", "partial"] | None = None


class MemorySaveRequest(BaseModel):
    content: str
    layer: str = "auto"
    expected_version: StrictStr | None = Field(default=None, max_length=200)


class PersonalMemoryConfigRequest(BaseModel):
    """前台个人记忆开关（只允许个人三开关，限额/后台配置不可写）。"""
    memory_enabled: StrictBool | None = None
    memory_auto_capture: StrictBool | None = None
    memory_tool_capture: StrictBool | None = None


class MemoryRestoreRequest(BaseModel):
    version_id: str
    expected_version: StrictStr | None = Field(default=None, max_length=200)


class ProjectContextSaveRequest(BaseModel):
    content: str


class ProjectDocumentCreateRequest(BaseModel):
    title: str
    content: str = ""


class ProjectDocumentUpdateRequest(BaseModel):
    content: str
    title: str | None = None


class MemoryCompressRequest(BaseModel):
    layer: str = "auto"
