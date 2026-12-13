"""Stable asset protocol adapter; no independent store or quota implementation."""
from dsh_plugin_runtime.public_services import ServiceDescriptor
from ._resource_library_bridge import HostedLibraryService

CORDIS_OWNER='platform-library-assets'
DEPENDENCIES=('platform.identity.directory.v1',)
DESCRIPTORS = (ServiceDescriptor('platform.library.assets.v1', 'library_assets', 'platform.library', 'request', 'library'),)


def create(options):
    from ..legacy_asset_reads import AssetProtocol, LegacyAssetReads
    from ..store import DB_PATH
    from pathlib import Path
    database=Path(options.get('db_path') or DB_PATH)
    services=options.get('services')
    directory=services['directory'] if services is not None else options.get('directory')
    return {'library_assets': AssetProtocol(HostedLibraryService('asset'),
        LegacyAssetReads(database, options.get('datasets_root') or database.parent/'datasets',
                         options.get('files_root') or database.parent/'files',directory=directory))}
