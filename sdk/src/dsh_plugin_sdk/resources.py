"""Public resource result/base contract; platform base re-exports this source."""
from pydantic import BaseModel, Field

class PluginQueryResult(BaseModel):
    ok: bool = True
    items: list[dict] = Field(default_factory=list)
    total: int = 0
    error: str = ""
    meta: dict = Field(default_factory=dict)  # 脱敏/可信度/SQL 等元信息（如 masked / data_updated_at / sql）


class PluginInvokeResult(BaseModel):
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


