"""Public resource result/base contract; platform base re-exports this source."""
from pydantic import BaseModel, Field, field_validator, model_serializer
from .localization import MessageDescriptor, normalize_message_code


class _ResourceResult(BaseModel):
    code: str | None = None
    message_descriptor: dict | None = None

    @field_validator('code', mode='before')
    @classmethod
    def _display_code(cls, value):
        return normalize_message_code(value)

    @field_validator('message_descriptor', mode='before')
    @classmethod
    def _display_descriptor(cls, value):
        try:
            return (MessageDescriptor.from_dict(value.to_dict()) if isinstance(value, MessageDescriptor)
                    else MessageDescriptor.from_dict(value)).to_dict()
        except (TypeError, ValueError):
            return None

    @model_serializer(mode='wrap')
    def _compatible_output(self, handler):
        result = handler(self)
        # Only the new empty top-level fields disappear. Business nulls remain null.
        for key in ('code', 'message_descriptor'):
            if result.get(key) is None:
                result.pop(key, None)
        return result

class PluginQueryResult(_ResourceResult):
    ok: bool = True
    items: list[dict] = Field(default_factory=list)
    total: int = 0
    error: str = ""
    meta: dict = Field(default_factory=dict)  # 脱敏/可信度/SQL 等元信息（如 masked / data_updated_at / sql）


class PluginInvokeResult(_ResourceResult):
    ok: bool = True
    result: dict = Field(default_factory=dict)
    error: str = ""


class ResourcePlugin:
    """插件基类。铁律（决定账 §9/§10）：
    1. 只实现 query/invoke，绝不自行调模型 / 派工具 / 跑推理循环（那属于 DSH runtime）。
    2. 只操作业务数据；绝不 import 主程序（apps.*）、绝不写主程序目录（写文件前必须过 assert_safe_write）。
    """

    plugin_type: str = ""
    label: str = ""
    kind: str = "retrieval"   # retrieval | action | mixed
    actions: list[str] = []   # 动作型插件声明的动作名（供路由 / 前端）
    default_config: dict = {}

    def __init__(self, config: dict | None = None):
        self.config = {**self.default_config, **(config or {})}

    def query(self, payload: dict) -> PluginQueryResult:
        """一次资源检索。检索型 / 混合型插件实现；动作型插件默认不支持。"""
        return PluginQueryResult(ok=False, error=f"插件 {self.plugin_type} 不支持检索（kind={self.kind}）")

    def invoke(self, payload: dict) -> PluginInvokeResult:
        """一次资源动作（发送 / 识别 / 转换 / 读写）。action 由 payload['action'] 指定。"""
        return PluginInvokeResult(ok=False, error=f"插件 {self.plugin_type} 不支持动作调用（kind={self.kind}）")


