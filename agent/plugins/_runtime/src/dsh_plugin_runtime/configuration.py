"""Compatibility export; configuration validation is single-sourced in the public SDK."""
from dsh_plugin_sdk.configuration import (ConfigValidationError, validate_configuration,
    is_nonsecret_configuration_field)

__all__ = ["ConfigValidationError", "validate_configuration", "is_nonsecret_configuration_field"]
