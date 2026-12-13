"""Request language data only; no policy reads, accounts or stored current value."""
from dsh_plugin_runtime.localization_context import LocalizationContextService, DESCRIPTORS as DESCRIPTORS

CORDIS_OWNER='platform-localization-service'

def create(options):
    return {'localization_context':LocalizationContextService()}
