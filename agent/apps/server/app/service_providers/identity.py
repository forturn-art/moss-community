"""Platform current-caller identity, without plugin-specific policy or data."""
from dsh_plugin_runtime.identity import CurrentIdentity, DESCRIPTORS as DESCRIPTORS

CORDIS_OWNER='platform-current-identity-service'

def _current_account(account_id):
    from ..auth import account_context
    return account_context(account_id)

def create(options):
    return {'current_identity':CurrentIdentity(_current_account)}
