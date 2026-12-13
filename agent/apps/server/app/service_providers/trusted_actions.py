"""Native consume-only verification; issuance stays at the composition root."""
from dsh_plugin_runtime.public_services import ServiceDescriptor
from ..trusted_actions import NativeTrustedActions

DESCRIPTORS = (ServiceDescriptor('platform.host.actions.v1','trusted_actions','platform.host','request'),)


def create(_options):
    return {'trusted_actions':NativeTrustedActions()}
