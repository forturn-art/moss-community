"""Trusted deployment paths, with no store, app startup or runtime imports."""
import os
from pathlib import Path


def _roots():
    project=os.environ.get('DSH_PROJECT_ROOT');source=os.environ.get('DSH_PLATFORM_SOURCE_ROOT')
    original=Path(__file__).resolve().parents[3]
    if project is None and source is None:return original,original
    if not project or not source:raise RuntimeError('platform_source_roots_required')
    result=[]
    for raw in (project,source):
        path=Path(raw)
        if (not path.is_absolute() or '..' in path.parts or not path.is_dir()
                or any(part.is_symlink() for part in (path,*path.parents))):
            raise RuntimeError('platform_source_root_invalid')
        result.append(path.resolve())
    if result[1]!=original:raise RuntimeError('platform_source_identity_mismatch')
    return tuple(result)


def workspace_root():
    """Original trusted data/config/plugin workspace; never the code snapshot."""
    return _roots()[0]


def platform_source_root():
    """Selected platform code tree; no live application fallback."""
    return _roots()[1]
