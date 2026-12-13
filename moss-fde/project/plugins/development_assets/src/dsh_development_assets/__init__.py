"""Development asset catalog and hosted adapter."""

from .catalog import CatalogError, CatalogSnapshot
from .hosted import HostedDevelopmentAssets, create_plugin

__all__ = ["CatalogError", "CatalogSnapshot", "HostedDevelopmentAssets", "create_plugin"]

__version__ = "0.2.0"
