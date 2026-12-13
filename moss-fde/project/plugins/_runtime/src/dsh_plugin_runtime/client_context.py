"""Compatibility export; new plugins import dsh_plugin_sdk.identity."""
from dsh_plugin_sdk.identity import TrustedClientContext, get_client_context

__all__ = ["TrustedClientContext", "get_client_context"]
