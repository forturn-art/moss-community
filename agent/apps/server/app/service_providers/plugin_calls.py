"""Platform assembly for the canonical public trusted peer provider."""
from dsh_plugin_runtime.plugin_calls import PluginCallService, DESCRIPTORS, INTERFACE

__all__=["PluginCallService","DESCRIPTORS","INTERFACE","create"]


def create(options):
    # Resolved at call time: provider assembly happens before the host is loaded.
    def get_host():
        from ..hosting import get_host as current_host
        return current_host()
    return {"plugin_calls": PluginCallService(get_host)}
