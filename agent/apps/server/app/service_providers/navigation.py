"""Trusted exports for the fixed catalog-owned navigation process."""
from dsh_plugin_runtime.public_services import ServiceDescriptor
from ..navigation_catalog import NavigationProcessAdapter

DESCRIPTORS=(ServiceDescriptor('platform.navigation.catalog.v1','navigation_catalog','platform.navigation','request'),)
MANIFEST_OWNER='platform-navigation'


def bind(owner,host_provider):return {'navigation_catalog':NavigationProcessAdapter(owner,host_provider)}
