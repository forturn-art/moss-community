"""Regular platform package; fixed deployments keep all lazy imports in one tree."""
import os
import sys
from pathlib import Path
from .platform_paths import workspace_root,platform_source_root

_WORKSPACE_ROOT=workspace_root()
_SOURCE_ROOT=platform_source_root()
if os.environ.get('DSH_PLATFORM_SOURCE_ROOT') is not None:
    expected=_SOURCE_ROOT/'apps/server/app'
    if Path(__file__).resolve()!=expected/'__init__.py':
        raise RuntimeError('platform_source_identity_mismatch')
    __path__=[str(expected)]
    for name,module in tuple(sys.modules.items()):
        if name!='app' and not name.startswith('app.'):continue
        paths=[getattr(module,'__file__',None),getattr(getattr(module,'__spec__',None),'origin',None),*getattr(module,'__path__',())]
        if any(not path or not Path(path).resolve().is_relative_to(expected) for path in paths):
            raise RuntimeError('platform_active_source_mismatch')
    sys.path[:]=[item for item in sys.path if item and (not (Path(item)/'app').is_dir() or Path(item).resolve()==_SOURCE_ROOT/'apps/server') and Path(item).resolve()!=_WORKSPACE_ROOT]
    if str(_SOURCE_ROOT) not in sys.path:sys.path.insert(0,str(_SOURCE_ROOT))
elif str(_WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0,str(_WORKSPACE_ROOT))
