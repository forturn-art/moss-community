"""Compatibility export; resource contracts are single-sourced in the public SDK."""
from dsh_plugin_sdk.resources import ResourcePlugin, PluginInvokeResult, PluginQueryResult

__all__ = ["ResourcePlugin", "PluginInvokeResult", "PluginQueryResult"]
