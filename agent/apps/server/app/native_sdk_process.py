"""Product compatibility URI; the implementation lives in the public runtime."""
from pathlib import Path
from .platform_paths import workspace_root, platform_source_root
import os  # Original diagnostic callers patch this shared OS module.
import sys
_FIXED_RUNTIME = 'DSH_RUNTIME_WHEEL' in os.environ or 'DSH_RUNTIME_WHEEL_SHA256' in os.environ
if _FIXED_RUNTIME:
    sys.path.insert(0,str(platform_source_root()/'plugins/_runtime'))
    from runtime_bootstrap import bootstrap_runtime
    bootstrap_runtime(workspace_root())
from dsh_plugin_runtime.native_process import NativeSDKProcess as PublicNativeSDKProcess, NativeSDKError

__all__ = ['NativeSDKProcess', 'NativeSDKError', 'os']


class NativeSDKProcess(PublicNativeSDKProcess):
    def __init__(self, *args, **kwargs):
        if _FIXED_RUNTIME:
            from dsh_plugin_runtime.native_assets import asset_path
            selected=asset_path('native-agent/product-entry.mjs')
            if kwargs.get('entry') is not None and Path(kwargs['entry']).resolve()!=selected:
                raise ValueError('runtime_fixed_asset_required')
        else:
            kwargs.setdefault('entry', platform_source_root() / 'plugins/_runtime/native-agent/product-entry.mjs')
        super().__init__(*args, **kwargs)
