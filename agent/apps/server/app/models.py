"""能力对象 · 数据模型（派生自架构基线 §3.2）。

能力 = 平台最小业务资产单元：目标 / 输入 / 能力 / 输出。
编排、规则、流程、引用属能力内部，不独立造对象（§3.2 / 冻结原则 #4）。
"""
from __future__ import annotations

from datetime import datetime, timezone

from pydantic import BaseModel, Field, field_validator, model_validator


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class OutputField(BaseModel):
    """能力输出字段（§3.2 输出=独立结构化定义）。稳定格式：模板 + 字段 + 确定性渲染。"""

    name: str                                # 字段名（说人话，展示标签）
    key: str = ""                            # 稳定字段标识（历史快照匹配用；空则回退 name）
    type: str = "text"                       # 取值 enum | number | text
    desc: str = ""                           # 字段说明
    optional: bool = False                   # 是否可缺省

    @model_validator(mode="after")
    def _default_key(self):
        """旧数据无 key：回退 name（名字作为稳定标识，兼容旧记录）。"""
        if not self.key:
            self.key = self.name
        return self


class StepResource(BaseModel):
    """处理步骤引用的资源（§5 资源打标签：input|proc|know|out）。"""

    target: str                              # 被引用资源 id 或标识
    tag: str = "know"                        # input | proc | know | out


class Step(BaseModel):
    """处理步骤 = 技能编排的最小节点（§15 / 能力治理设计 §2 处理=流程图）。"""

    id: str = ""                             # 节点 id（流程图唯一标识）
    name: str = ""                           # 技能名（旧 ability.skill 迁移到此）
    desc: str = ""                           # 怎么做（旧 ability.description 迁移到此）
    resources: list[StepResource] = Field(default_factory=list)
    rules: list[str] = Field(default_factory=list)
    exception: str = ""                      # 异常处理
    gate: str = ""                           # 门槛（如「识别率 100%」）
    process_doc: str = ""                    # 过程文档（md 等）
    output_format: str = ""                  # 输出格式


class OutputList(list):
    """list[OutputField]，按字段名迭代，兼容旧代码 `', '.join(spec.outputs)`（runtime.py compose_task）。

    注意：索引 `spec.outputs[i]` 返回 OutputField（结构化）；迭代 `for o in spec.outputs` 返回 name 字符串（兼容旧语义）。
    """

    def __iter__(self):
        for o in super().__iter__():
            yield o.name if isinstance(o, OutputField) else str(o)


class AbilityRef(BaseModel):
    """能力内部「怎么做」= 技能编排（步骤列表）。§15 DSH 承载 skill 调用。

    兼容：旧数据 `{skill, description}` 自动迁移为单个 step（name=skill，desc=description）。
    兼容属性 `skill`/`description`：返回第一个 step 的 name/desc，供 runtime.py 等旧代码读取。
    """

    steps: list[Step] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy(cls, data):
        if isinstance(data, cls) or not isinstance(data, dict):
            return data
        if "steps" in data:
            return data
        skill = data.get("skill", "")
        description = data.get("description", "")
        if skill or description:
            return {"steps": [{"id": "", "name": skill, "desc": description}]}
        return {"steps": []}

    @property
    def skill(self) -> str:
        """兼容属性：第一个 step 的 name（旧 ability.skill）。"""
        return self.steps[0].name if self.steps else ""

    @property
    def description(self) -> str:
        """兼容属性：第一个 step 的 desc（旧 ability.description）。"""
        return self.steps[0].desc if self.steps else ""


class Ref(BaseModel):
    """能力内部引用：子能力（=拼接）或资源（外调）。§2.4 能力引用资源，单向。"""

    kind: str = "resource"  # "capability" | "resource"
    target: str             # 被引用的能力 id 或资源标识
    role: str = ""          # 引用角色说明


class CapabilitySpec(BaseModel):
    """能力对象的最小四项 + 内部丰富项（不升级成对象）。§3.2"""

    goal: str                                     # 目标：完成什么工作
    inputs: list[str] = Field(default_factory=list)    # 输入
    ability: AbilityRef = Field(default_factory=AbilityRef)  # 能力：怎么做（技能编排 steps）
    outputs: list[OutputField] = Field(default_factory=list)   # 输出（结构化字段）
    refs: list[Ref] = Field(default_factory=list)      # 引用：子能力 + 资源

    @field_validator("outputs", mode="before")
    @classmethod
    def _migrate_outputs(cls, v):
        """旧数据 outputs 为 list[str]；迁移为 {name, type:"text", optional:false}。"""
        if not isinstance(v, list):
            return v
        out = []
        for i in range(len(v)):  # 用索引取值，避开 OutputList.__iter__（返回 name）
            o = v[i]
            if isinstance(o, (OutputField, dict)):
                out.append(o)
            elif isinstance(o, str):
                out.append({"name": o, "type": "text", "optional": False})
            else:
                out.append(o)
        return out

    @field_validator("outputs", mode="after")
    @classmethod
    def _output_list(cls, v):
        return OutputList(v)


class CapabilityVersion(BaseModel):
    version_no: int          # 主版本号（重大发布 +1）
    minor_no: int = 0        # 次版本号（小步发布 +1；重大发布归 0）
    spec: CapabilitySpec
    status: str            # "pending" | "formal" | "personal"
    created_at: str


class Capability(BaseModel):
    id: str
    name: str
    active_version_no: int = 0  # 当前正式主版本号；0 表示尚无正式版本
    active_minor_no: int = 0    # 当前正式次版本号
    category: str = "未分类"  # 能力分类（后台能力治理维护）
    sort_order: int = 0  # 分类内排序（拖拽调整）
    tags: list[str] = Field(default_factory=list)  # 标签（≤3，决定账 #41）
    icon: str = "box"  # 图标（换图标，决定账 #41）
    archived: bool = False  # 是否归档（归档=从正式列表隐藏，可恢复）
    mount: str = "chat"  # 挂载方式：none(不挂)/task(挂任务)/chat(挂对话)/both(都挂)，默认挂对话
    expires_at: str | None = None  # 有效期截止日（YYYY-MM-DD）；到期自动卸载（从对话/任务面下架，数据保留可续期）
    status: str = "active"  # 派生「上架/下架」：active 上架 / offline 下架（由 archived/mount/expires_at 统一计算，决定账 #22）
    offline_reason: str | None = None  # 下架原因：manual 手动下架 / expired 到期 / unmounted 未挂载
    versions: list[CapabilityVersion] = Field(default_factory=list)


class CapabilityInstance(BaseModel):
    """前台实例（§21.9 个人尝试 / 前台分支）：租户级能力副本，区别于后台正式能力。R13/R14 预留。"""

    id: str
    capability_id: str
    tenant_id: str
    base_version_no: int
    local_spec: CapabilitySpec
    updated_at: str


class Conflict(BaseModel):
    """演算产出的冲突清单（后台改动 vs 前台实例改动）。R13 再填充。"""

    capability_id: str
    version_no: int
    instance_id: str
    diffs: list[dict] = Field(default_factory=list)


class RunRecord(BaseModel):
    id: str
    capability_id: str
    version_no: int
    input: dict
    output: dict
    created_at: str
    tenant: str = "default"


class CapabilityRunHistoryItem(RunRecord):
    details_visible: bool


# ---------- 资源对象（§5 · 资源 = 插件 · 设计哲学基线 §4） ----------

class ResourceSpec(BaseModel):
    """资源对象：公共供给资产。每个资源是一个插件，独立配置（无统一模板）。"""

    name: str
    description: str = ""
    plugin: str                                  # 插件类型标识（policy-library / rule-library / ...）
    tag: str = "know"                            # 资源标签：input | proc | know | out（§5）
    config: dict = Field(default_factory=dict)   # 插件专属配置


class ResourceVersion(BaseModel):
    version_no: int
    spec: ResourceSpec
    status: str            # "pending" | "formal"
    created_at: str


class Resource(BaseModel):
    id: str
    name: str
    plugin: str
    category: str = "通用资源"  # 资源分类：专业资源 / 通用资源
    tags: list[str] = Field(default_factory=list)  # 标签（≤3，决定账 #41）
    icon: str = "database"  # 图标（换图标，决定账 #41）
    archived: bool = False  # 是否归档
    sort_order: int = 0  # 分类内排序
    mount: str = "chat"  # 挂载方式：none(不挂)/task(挂任务)/chat(挂对话)/both(都挂)，默认挂对话
    expires_at: str | None = None  # 有效期截止日（YYYY-MM-DD）；到期自动卸载（数据保留可续期）
    status: str = "active"  # 派生「上架/下架」：active 上架 / offline 下架（决定账 #22）
    offline_reason: str | None = None  # 下架原因：manual / expired / unmounted
    active_version_no: int = 0
    versions: list[ResourceVersion] = Field(default_factory=list)


class ResourceQueryRecord(BaseModel):
    id: str
    resource_id: str
    version_no: int
    input: dict
    output: dict
    created_at: str
    tenant: str = "default"


# ---------- 任务对象（§13 轻工作台：定时/周期/事件触发任务） ----------

class TaskSpec(BaseModel):
    """任务 = 自然语言描述 + 可选引用能力 + 调度（统一对话驱动模型）。"""

    name: str
    prompt: str = ""                                # 任务的自然语言描述（核心字段）
    refined_prompt: str = ""                        # AI 整理后的精炼描述
    capability_id: str = ""                         # 向后兼容：单能力引用（旧数据）
    capability_ids: list[str] = Field(default_factory=list)  # 引用能力列表（多选）
    project_id: str = ""                            # 作用项目 ID（可选）
    schedule: dict = Field(default_factory=dict)   # {"type":"monthly|weekly|daily|once|event","at":"09:00","day":1,"event":"..."}
    input: dict = Field(default_factory=dict)      # 运行输入（传给能力 + 引用的资源）
    enabled: bool = True
    key_requirement: str = ""                       # 关键要求（自由文本，补充能力输入之外的要求）


class Task(BaseModel):
    id: str
    name: str
    prompt: str = ""                                # 任务的自然语言描述
    refined_prompt: str = ""                        # AI 整理后的精炼描述
    capability_id: str = ""                         # 向后兼容
    capability_ids: list[str] = Field(default_factory=list)  # 引用能力列表
    project_id: str = ""                            # 作用项目 ID
    schedule: dict | None
    input: dict
    enabled: bool
    last_run_at: str | None = None
    next_run_at: str | None = None
    created_at: str
    tenant: str = "default"
    owner_account_id: str = ""                      # 归属账号（每用户配额计量，非租户合计）
    status: str = "enabled"                         # enabled | paused | stopped | running
    key_requirement: str = ""                       # 关键要求


class TaskRunRecord(BaseModel):
    id: str
    task_id: str
    capability_id: str
    input: dict
    output: dict
    created_at: str
    tenant: str = "default"
    owner_account_id: str = ""                      # 归属账号（每用户配额计量）
    capability_name: str = ""                       # 执行时能力名称快照
    task_name: str = ""                             # 执行时任务名称快照（改名不影响历史）
    version_no: int = 0                             # 执行时能力主版本快照
    minor_no: int = 0                               # 执行时能力次版本快照
    status: str = "success"                         # success | failed | stopped | running | incomplete
    started_at: str = ""                            # 执行开始时间
    finished_at: str = ""                           # 执行结束时间
    is_trial: bool = False                          # 是否试运行（草稿，未落正式计划）


class FileRef(BaseModel):
    """资料库文件（元数据）。会话上传 / 能力产物的可追溯引用。"""

    id: str
    name: str
    type: str          # pdf / xls / img / doc
    size: str = ""
    source: str = ""   # 会话上传 / 能力产物
    tenant: str = "default"
    created_at: str


# ---------- 会话（对话历史 · DSH 式：标题 + 状态 + 消息） ----------

class Conversation(BaseModel):
    id: str
    name: str
    status: str = "done"      # "done"（完成，绿点）| "thinking"（思考中，蓝点）
    tenant: str = "default"
    archived: bool = False    # 是否归档（§左侧导航：会话可归档）
    project: str | None = None  # 装入的项目（项目 id；None 表示未分组）
    model: str | None = None  # 会话级模型（None 表示默认模型）
    created_at: str
    updated_at: str


class Message(BaseModel):
    id: str
    conversation_id: str
    role: str                 # "user" | "assistant"
    content: str
    created_at: str


class Project(BaseModel):
    """项目（工作区文件夹）：会话可装入项目，导航栏分组展示。"""

    id: str
    name: str
    description: str = ""
    created_at: str
