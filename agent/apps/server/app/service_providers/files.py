"""Files already authorized by the calling platform consumer."""
from dsh_plugin_runtime.file_access import FileAccess
from dsh_plugin_runtime.public_services import ServiceDescriptor

DESCRIPTORS = (ServiceDescriptor('platform.files.access.v1', 'file_access', 'platform.files', 'request', 'self'),)

def create(options):
    return {'file_access': FileAccess()}
