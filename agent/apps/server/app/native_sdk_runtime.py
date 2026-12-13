"""Platform composition keeps original data/home/URI and trusted providers."""
from pathlib import Path
from .platform_paths import workspace_root, platform_source_root
import os
import sys
_FIXED_RUNTIME = 'DSH_RUNTIME_WHEEL' in os.environ or 'DSH_RUNTIME_WHEEL_SHA256' in os.environ
if _FIXED_RUNTIME:
    sys.path.insert(0,str(platform_source_root()/'plugins/_runtime'))
    from runtime_bootstrap import bootstrap_runtime
    bootstrap_runtime(workspace_root())
from dsh_plugin_runtime.native_runtime import NativeRuntime
from dsh_plugin_runtime.native_host import attach_native_to_app as _attach_native_to_app
from dsh_plugin_runtime.product import ProductModelBridge
from dsh_plugin_runtime.processes import ProcessSupervisor
from .native_sdk_process import NativeSDKProcess, NativeSDKError

__all__ = ['ProductNativeRuntime','attach_native_to_app','NativeSDKError','create_isolated_sdk','native_service_module']


def attach_native_to_app(app, managed, get_current_account, **options):
    """Bind product admin actions alongside the original native governance."""
    installed = _attach_native_to_app(app, managed, get_current_account, **options)
    from .api.market_package_install import mount_market_package_install
    mount_market_package_install(installed, managed, get_current_account)
    get_notices = getattr(installed.state, 'get_plugin_completion_notices', None)
    if callable(get_notices):
        from .services.plugin_completion_notices import mount_lifecycle
        mount_lifecycle(installed, get_notices, enabled=os.environ.get('DSH_PAUSE_BACKGROUND') != '1')
    return installed


def _installation(root):
    return root/'sandbox/dsh-standalone/0.2.2-rc.5'


def native_service_module():
    if _FIXED_RUNTIME:
        from dsh_plugin_runtime.native_assets import asset_path
        return asset_path('cordis-bridge/python-service.mjs').as_uri()
    return (platform_source_root()/'plugins/_runtime/cordis-bridge/python-service.mjs').as_uri()


def create_isolated_sdk(directory, *, executor, entries):
    """Same trusted SDK/assets, separate state; never create or bind a model bridge."""
    directory=Path(directory).resolve()
    return NativeSDKProcess(_installation(workspace_root()),
        directory/'sdk-home',directory/'workspace',executor=executor,product_entries=entries)


class ProductNativeRuntime(NativeRuntime):
    def __init__(self,project_root,data_dir,*,manifests,services,credentials,
                 env_provider,model_service_factory,authorize,source_policy=None,
                 host_authorization_verifier=None, before_close=None, approved_remote_ids=(),
                 approved_provider_retirement=None):
        if before_close is not None and not callable(before_close):
            raise ValueError('native_before_close_contract_required')
        self._before_close = before_close
        root=Path(project_root).resolve()
        processes=ProcessSupervisor()
        if _FIXED_RUNTIME:
            from dsh_plugin_runtime.native_assets import asset_path
            models=ProductModelBridge(root,processes,env_provider=env_provider,
                                      entry=asset_path('model-bridge/bin/model-bridge.mjs'))
        else:
            models=ProductModelBridge(root,processes,env_provider=env_provider)
        super().__init__(root,data_dir,installation=_installation(root),
            manifests=manifests,services=services,credentials=credentials,model_bridge=models,
            model_service_factory=model_service_factory,authorize=authorize,source_policy=source_policy,
            host_authorization_verifier=host_authorization_verifier,
            processes=processes,service_module=(native_service_module() if _FIXED_RUNTIME
                else (root/'plugins/_runtime/cordis-bridge/python-service.mjs').as_uri()),
            **({'approved_remote_ids':approved_remote_ids} if approved_remote_ids != () else {}),
            **({'approved_provider_retirement':approved_provider_retirement} if approved_provider_retirement is not None else {}))

    def close(self):
        # A failed quiesce must not bypass physical SDK/model teardown.
        before_error = None
        try:
            if self._before_close is not None:
                self._before_close()
        except BaseException as exc:
            before_error = exc
        try:
            result = super().close()
        except BaseException:
            self.phase = 'failed'
            raise
        if before_error is not None:
            self.phase = 'failed'
            raise before_error
        return result

    @staticmethod
    def _make_sdk(*args,**kwargs):
        return NativeSDKProcess(*args,**kwargs)
