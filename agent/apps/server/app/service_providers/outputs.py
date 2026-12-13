"""Generated-file store rooted beside the actual platform FileStore."""
from pathlib import Path
from dsh_plugin_runtime.outputs import OutputStore
from dsh_plugin_runtime.public_services import ServiceDescriptor
from ..store import DB_PATH

CORDIS_OWNER='platform-outputs'

DESCRIPTORS=(ServiceDescriptor('platform.outputs.v1','outputs','platform.outputs','request','self'),)

def create(options):
    return {'outputs':OutputStore(Path(options.get('db_path') or DB_PATH).parent/'tool-outputs')}
