"""Stable plugin contracts. Host and lifecycle implementations are intentionally absent."""
from .contracts import HostContext, Manifest, MonitoringConfig, SQLResult, CredentialResolver, SQLGateway
from .identity import Principal, TrustedClientContext, get_client_context, require_principal
from .errors import HostError, ServiceContractError, RemoteServiceError
from .clients import CurrentIdentityClient
from .services import ServiceDescriptor, DirectoryReadContract

__version__ = "1.0.0"
CONTRACT_VERSION = 1
__all__ = ["HostContext", "Manifest", "MonitoringConfig", "SQLResult", "CredentialResolver", "SQLGateway", "Principal", "TrustedClientContext", "get_client_context", "require_principal", "HostError", "ServiceContractError", "RemoteServiceError", "CurrentIdentityClient", "ServiceDescriptor", "DirectoryReadContract", "CONTRACT_VERSION"]
