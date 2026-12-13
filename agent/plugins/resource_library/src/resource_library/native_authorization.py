"""Current worker's exact host proof; never an issuer or business RPC facade."""
from dsh_plugin_runtime.host_authorization import HostCallAuthorization


def is_call_authorization(proof):
    if type(proof) is HostCallAuthorization:
        return True
    try:
        from dsh_plugin_runtime.process_authorization import RemoteHostCallAuthorization
    except ImportError:
        return False
    return type(proof) is RemoteHostCallAuthorization


class RemoteNativeActions:
    """Rebuild only this plugin's original envelope for the SDK's exact proof."""
    def __init__(self, instance):
        self.instance = instance

    def consume(self, capability, action, payload, principal, instance):
        try:
            from dsh_plugin_runtime.process_authorization import RemoteHostCallAuthorization
        except ImportError:
            raise PermissionError('trusted_action_rejected') from None
        if (type(capability) is not RemoteHostCallAuthorization or instance is not self.instance
                or getattr(instance.context, 'plugin_id', None) != 'resource-library'
                or not isinstance(action, str) or not isinstance(payload, dict)):
            raise PermissionError('trusted_action_rejected')
        capability.require('invoke', {'operation': 'library', **payload}, principal)
