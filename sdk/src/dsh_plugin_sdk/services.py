"""Public service declarations, independent from the managed provider registry."""
import re
from dataclasses import dataclass
from .errors import ServiceContractError

_INTERFACE = re.compile(r'[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)*\.v[1-9][0-9]*\Z')

@dataclass(frozen=True)
class ServiceDescriptor:
    interface: str
    key: str
    provider: str
    scope: str
    config_owner: str = 'none'
    kind: str = 'platform'

    def __post_init__(self):
        if not _INTERFACE.fullmatch(self.interface) or not self.key or not self.provider:
            raise ServiceContractError('invalid_service_descriptor')
        if self.scope not in {'platform', 'tenant', 'request', 'package'} or self.kind not in {'platform', 'package'}:
            raise ServiceContractError('invalid_service_descriptor')


@dataclass(frozen=True)
class DirectoryReadContract:
    """One pilot operation; trusted implementations keep all business behavior."""
    descriptor: ServiceDescriptor
    action: str
    request_fields: frozenset
    result_fields: frozenset

