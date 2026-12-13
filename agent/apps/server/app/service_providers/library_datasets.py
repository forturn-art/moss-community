"""Stable structured-data contract; sole business owner is the hosted library."""
from dsh_plugin_runtime.public_services import ServiceDescriptor
from ._resource_library_bridge import HostedDatasetService

CORDIS_OWNER='platform-library-datasets'
DEPENDENCIES=('resource.library.catalog.query.v1',)
DESCRIPTORS = (ServiceDescriptor('platform.library.datasets.v1', 'library_datasets', 'platform.library', 'request', 'library'),)


def create(_options):
    return {'library_datasets':HostedDatasetService()}
