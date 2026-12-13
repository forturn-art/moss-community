from dsh_plugin_runtime.public_services import ServiceDescriptor

PLUGIN_REQUIRED_PERMISSIONS = {"web-search": frozenset({"resource:query"})}

class PluginAccessService:
    """可调用授权（公共边界）：按「主机启用 + 所需权限」判断可调用。

    权限判定遵守当前已展开并扣除排除项的控制权限；租户管理员标记不绕过排除。web-search 内部调用已由 host.call 的 require_principal 强制；本服务供插件/未来
    hosted HTTP 消费方做共享边界复查。
    """

    def __init__(self, plugin_enabled=None):
        self._plugin_enabled = plugin_enabled

    def check(self, plugin_id: str, principal) -> bool:
        perms = set(getattr(principal, "permissions", set()) or set())
        admin = "platform:admin" in perms
        required = PLUGIN_REQUIRED_PERMISSIONS.get(plugin_id, frozenset())
        if required and not admin and not required.issubset(perms):
            return False
        if self._plugin_enabled is not None:
            try:
                if not self._plugin_enabled(plugin_id):
                    return False
            except Exception:
                return False
        return True




DESCRIPTORS = (ServiceDescriptor("platform.plugin.access.v1", "plugin_access", "platform.access", "request"),)
def create(options):
    return {"plugin_access": PluginAccessService(options.get("plugin_enabled"))}
