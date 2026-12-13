"""Stable public exception identities; no retry or failure conversion policy."""

class HostError(RuntimeError):
    pass


class ServiceContractError(ValueError):
    pass


class RemoteServiceError(ValueError):
    pass

CALL_REJECTION_MESSAGES = {
    'peer_interface_unavailable': '所需插件接口当前不可用或未获调用权限。',
    'plugin_unavailable': '插件当前不能接收本次调用。',
    'provider_dependency_unavailable': '插件所需的必需服务当前不可用。',
    'worker_unavailable': '插件工作进程当前不可用。',
    'public_service_unavailable': '所需的公开服务当前不可用。',
    'plugin_retired': '插件已退役，当前不能调用。',
}
