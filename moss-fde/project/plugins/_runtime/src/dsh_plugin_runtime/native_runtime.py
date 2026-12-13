"""One SDK composition, with Cordis-owned Python lifecycle and trusted models."""
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
import time
import math
import hashlib
import json
import threading
import uuid
import stat
from copy import deepcopy
from contextlib import nullcontext

from dsh_plugin_runtime.cordis_catalog import cordis_entry, python_registration
from dsh_plugin_runtime.cordis_executor import CordisPythonExecutor
from dsh_plugin_runtime.cordis_host import CordisHostFacade
from dsh_plugin_runtime.cordis_governance_client import CordisGovernanceClient
from dsh_plugin_runtime.host import HostContext
from dsh_plugin_runtime.model_service import HostModelFacade, install_model_dispatcher, ManagedModelSupply
from dsh_plugin_runtime.processes import ProcessSupervisor
from dsh_plugin_runtime.product import ProductModelBridge
from dsh_plugin_runtime.public_services import catalog_for, parse_interfaces, parse_optional_dependencies, validate_dependency_cycles, ManagedServices, ServiceProvider, ManifestServices, ServiceContractError
from dsh_plugin_runtime.source_guard import SourceProtectionPolicy, set_policy
from .native_process import NativeSDKProcess, NativeSDKError
from .native_assets import asset_path
from .plugin_calls import PluginCallService
from .ui_assets import is_ui_only
from .process_transport import fixed_package, prepare_fixed_catalog


def _dependency_checked_factory(factory, manifests, plugin_id):
    """Reject only the actual target activation through the existing executor."""
    def create():
        validate_dependency_cycles(manifests, (plugin_id,))
        return factory()
    return create


_BASELINE_AUTHORITY=object()

class _LoadedBaselineCapture:
    """RAM-only capability from a trusted deployment's live probes, never wire data."""
    def __init__(self,authority,*,observe,stopped,validate,verify_fixed,sdk,catalog,packages,observation,home):
        if authority is not _BASELINE_AUTHORITY:raise ValueError('loaded_baseline_capture_required')
        self._observe=observe;self._stopped=stopped;self._validate=validate;self._verify_fixed=verify_fixed;self._sdk=sdk
        self._catalog=deepcopy(catalog);self._packages=deepcopy(packages)
        self._observation=deepcopy(observation);self._home=home;self._checked=0;self._used=False
    def recheck(self):
        if self._used:raise ValueError('loaded_baseline_capture_used')
        current,packages=self._validate(self._observe())
        if current!=self._observation or packages!=self._packages or self._sdk._baseline_home_receipt()!=self._home:
            raise ValueError('loaded_baseline_changed')
        self._checked=time.monotonic()
        return True


_CORE_TASK = 'fde-task-management'
_CORE_TASK_DELTA = {'src/main.py', 'ui/admin.js'}


def _prepare_sealed_task_package(context, manifest, root, hashes):
    from .development_sources import manifest_source_snapshot
    if manifest.plugin_id != _CORE_TASK or is_ui_only(manifest):
        raise ValueError('sealed_core_package_invalid')
    base, _, _ = fixed_package(context, manifest=manifest)
    if base['digest'] != hashes['base_package_sha256']:
        raise ValueError('sealed_core_package_base_mismatch')
    source = manifest_source_snapshot(manifest.metadata)
    candidate = prepare_fixed_catalog(context, manifest, {'kind':'sealed-core-task-package'},
        source, None, approved_source=(root, hashes['package_sha256']))
    after = candidate['fixed']['files']
    before = base['files']
    if (set(after) != set(before)
            or {name for name in before if before[name] != after[name]} != _CORE_TASK_DELTA):
        raise ValueError('sealed_core_package_delta_invalid')
    return candidate


class NativeRuntime:
    def __init__(self,project_root,data_dir,*,installation,manifests,services,credentials,
                 model_bridge,model_service_factory,authorize,source_policy=None,
                 processes=None,service_module=None,host_authorization_verifier=None,
                 sdk_state_root=None, approved_remote_ids=(), approved_provider_retirement=None,
                 entry_governance_permission='platform:admin',standalone_continuations=False,sdk_entry=None,
                 catalog_package_for=None,catalog_protected_ids=(),catalog_plugin_root=None,
                 catalog_sealed_baseline=False,sealed_core_ui=None,sealed_core_package=None):
        approved=manifests if isinstance(manifests,dict) else dict(manifests)
        self._catalog_binding=services.get('_manifest_catalog')
        if catalog_package_for is not None and (not callable(catalog_package_for) or self._catalog_binding is None):
            raise ValueError('trusted_catalog_binding_required')
        self._catalog_plugin_root=Path(project_root).resolve()/'plugins'
        if catalog_plugin_root is not None:
            root=Path(catalog_plugin_root)
            if (catalog_package_for is None or not root.is_absolute()
                    or root.resolve()!=root or not root.is_dir()):
                raise ValueError('trusted_catalog_binding_required')
            self._catalog_plugin_root=root
        self._catalog_package_for=catalog_package_for
        if type(catalog_sealed_baseline) is not bool or (catalog_sealed_baseline and catalog_plugin_root is None):
            raise ValueError('trusted_catalog_binding_required')
        self._catalog_sealed_baseline=catalog_sealed_baseline
        if catalog_protected_ids and (catalog_package_for is None or not isinstance(catalog_protected_ids,(tuple,frozenset))
                or any(not isinstance(key,str) or key not in approved for key in catalog_protected_ids)):
            raise ValueError('trusted_catalog_binding_required')
        self._catalog_protected_ids=frozenset(catalog_protected_ids)
        self._sealed_core_ui={}
        if sealed_core_ui is not None:
            if (not catalog_sealed_baseline or not isinstance(sealed_core_ui,dict)
                    or not set(sealed_core_ui)<=self._catalog_protected_ids):
                raise ValueError('trusted_catalog_binding_required')
            plugins=Path(project_root).resolve()/'plugins'
            for key,files in sealed_core_ui.items():
                root=plugins/approved[key].plugin_dir.name
                if not root.is_dir() or root.resolve()!=root:
                    raise ValueError('trusted_catalog_binding_required')
                self._sealed_core_ui[key]=(root,deepcopy(files))
        self._sealed_core_package=None
        if sealed_core_package is not None:
            if (not catalog_sealed_baseline or self._sealed_core_ui
                    or _CORE_TASK not in self._catalog_protected_ids
                    or type(sealed_core_package) is not dict
                    or set(sealed_core_package)!={'base_package_sha256','package_sha256'}
                    or any(not isinstance(v,str) or len(v)!=64 or any(c not in '0123456789abcdef' for c in v)
                           for v in sealed_core_package.values())
                    or sealed_core_package['base_package_sha256']==sealed_core_package['package_sha256']):
                raise ValueError('trusted_catalog_binding_required')
            # The sealed executable package stays separate from the client files
            # shipped under plugins/, which evolve independently of the catalog.
            root=Path(project_root).resolve()/'fde-core-package'
            if not root.is_dir() or root.resolve()!=root:
                raise ValueError('trusted_catalog_binding_required')
            self._sealed_core_package=(root,deepcopy(sealed_core_package))
        self._catalog_permission=entry_governance_permission if catalog_package_for is not None else 'platform:admin'
        self._catalog_lock=threading.RLock()
        self._catalog_previews={}
        self._startup_catalog=None
        self._virgin_catalog_home=False
        self._sealed_catalog_manifests={}
        if self._catalog_binding is not None:
            from .manifest_catalog import read_manifest_catalog
            path,digest=self._catalog_binding
            selected=read_manifest_catalog(path,digest,plugin_root=self._catalog_plugin_root)
            if set(selected)!=set(approved) or any(selected[k].metadata!=approved[k].metadata or selected[k].plugin_dir!=approved[k].plugin_dir for k in selected):
                raise ValueError('approved_manifest_catalog_mismatch')
            if self._catalog_sealed_baseline:
                self._sealed_catalog_manifests={k:(m.plugin_dir,deepcopy(m.metadata)) for k,m in selected.items()}
            self._catalog_binding=(str(Path(path).resolve()),digest)
            home=Path(sdk_state_root or data_dir)/'sdk-home'
            self._virgin_catalog_home=(not home.is_symlink() and
                (not home.exists() or home.is_dir() and not any(home.iterdir())))
            marker=home/'.product-native-owner.json'
            if marker.exists():
                owner=json.loads(marker.read_text())
                saved=owner.get('approved_catalog')
                if saved is not None:
                    NativeSDKProcess._read_home_owner(marker)
                    raw=json.loads((home/'cordis.patch.yml').read_text())
                    if (marker.is_symlink() or owner.get('installation')!=str(Path(installation).resolve())
                            or owner.get('profile')!='product-native'):
                        raise ValueError('native_home_not_owned')
                    actual_hash=NativeSDKProcess._patch_hash(raw)
                    transition=owner.get('upgrade_from_patch_sha256')
                    if actual_hash!=owner.get('patch_sha256') or transition is not None:
                        # Only the exact journaled previous->target profile is a
                        # legal interrupted os.replace boundary. The SDK's same
                        # validators finish it before starting any native child.
                        target_patch=deepcopy(raw)
                        rows=[row for block in target_patch for row in block.get('insert',[])
                              if row.get('id')=='product-owned']
                        if len(rows)!=1 or saved.get('state')!='pending':raise ValueError('native_home_not_owned')
                        rows[0]['config']['initial']=deepcopy(saved.get('request',{}).get('new_entries'))
                        if (NativeSDKProcess._patch_hash(target_patch)!=owner.get('patch_sha256')
                                or not isinstance(transition,str)
                                or actual_hash not in {transition,owner.get('patch_sha256')}):
                            raise ValueError('native_home_not_owned')
                        if owner.get('approved_evolution') is not None:
                            control=owner['approved_evolution']
                            previous=NativeSDKProcess._check_evolution(control,target_patch,owner)
                            if control['from_hash']!=transition or actual_hash==transition and previous!=raw:
                                raise ValueError('native_home_not_owned')
                        elif owner.get('approved_append') is not None:
                            control=NativeSDKProcess._check_approved_append(owner['approved_append'],target_patch,owner)
                            if control['from_hash']!=transition:raise ValueError('native_home_not_owned')
                        else:raise ValueError('native_home_not_owned')
                    target=saved['catalog']
                    if Path(target['path']).parent!=Path(path).resolve().parent:
                        raise ValueError('approved_manifest_catalog_invalid')
                    selected=read_manifest_catalog(target['path'],target['sha256'],plugin_root=self._catalog_plugin_root)
                    approved.clear();approved.update(selected)
                    self._catalog_binding=(target['path'],target['sha256'])
                    self._startup_catalog=saved
        self._approved_manifests=approved
        if any(key!=manifest.plugin_id for key,manifest in approved.items()):
            raise ValueError('approved_manifest_identity_required')
        if (not isinstance(approved_remote_ids,(tuple,list))
                or any(not isinstance(key,str) or key not in approved for key in approved_remote_ids)
                or len(set(approved_remote_ids))!=len(approved_remote_ids)
                or (approved_remote_ids and len(approved_remote_ids)>=len(approved))):
            raise ValueError('native_invalid_remote_ids')
        remote_ids=tuple(approved_remote_ids)
        if not callable(authorize):
            raise ValueError('native_trusted_supply_required')
        if model_bridge is None:
            # Absence is explicit, never a fabricated healthy bridge. All approved
            # entries may activate; unknown mandatory closure is not proof of safety.
            model_keys={'models','embeddings','tasks','background_tasks'}
            if standalone_continuations:
                if 'background_tasks' in services or not any(
                        type(provider) is ServiceProvider and any(
                            row.interface=='platform.tasks.background.v1' and row.key=='background_tasks'
                            for row in provider.descriptors)
                        for provider in services.get('_cordis_providers',())):
                    raise ValueError('native_trusted_supply_required')
            required=False
            for manifest in approved.values():
                hosting=manifest.metadata.get('hosting',{})
                consumes=(parse_interfaces(manifest.metadata) or {}).get('consumes',())
                optional=parse_optional_dependencies(manifest.metadata)['plugins']
                required = required or hosting.get('ai_uses') is not None or any(
                    interface.startswith(('platform.models.','platform.tasks.'))
                    and not (standalone_continuations and interface=='platform.tasks.background.v1')
                    for interface in consumes)
                required = required or any(dependency not in approved and dependency not in optional
                    for dependency in manifest.dependencies)
            if model_service_factory is not None or model_keys.intersection(services) or required:
                raise ValueError('native_trusted_supply_required')
        elif (not callable(model_service_factory) or any(
                not callable(getattr(model_bridge,key,None)) for key in ('start','close','health'))):
            raise ValueError('native_trusted_supply_required')
        self.root=Path(project_root).resolve()
        self.data_dir=Path(data_dir).resolve()
        policy=source_policy or SourceProtectionPolicy([self.root])
        if not isinstance(policy,SourceProtectionPolicy):
            raise TypeError('invalid_source_protection_policy')
        self.sdk_state_root=self.data_dir
        self.artifact_root=self.root/'.dsh-runtime-artifacts'
        if sdk_state_root is not None:
            # This is trusted deployment input, never a plugin/request payload.
            try:
                candidate=Path(sdk_state_root)
                if (not candidate.is_absolute() or any(part.is_symlink() for part in (candidate,*candidate.parents))
                        or (candidate.exists() and not candidate.is_dir())):
                    raise ValueError
                state=candidate.resolve()
                forbidden=[self.root,self.data_dir,Path(installation).resolve(),
                    Path(__file__).resolve().parents[2],*policy.allowed_roots,
                    *(manifest.plugin_dir.resolve() for manifest in approved.values())]
                if any(state==root or state.is_relative_to(root) or root.is_relative_to(state) for root in forbidden):
                    raise ValueError
            except (TypeError,ValueError,OSError):
                raise ValueError('native_sdk_state_root_invalid') from None
            self.sdk_state_root=state
            self.artifact_root=state/'artifacts'
            policy=SourceProtectionPolicy([*policy.protected_roots,state],policy.allowed_roots)
        # Validate both roots before creating either. Business data identity stays
        # unchanged; SDK-owned state is never added to worker writable roots.
        self.data_dir.mkdir(parents=True,exist_ok=True,mode=0o700)
        if sdk_state_root is not None:self.sdk_state_root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.phase='stopped'
        set_policy(policy)
        self.processes=processes or ProcessSupervisor()
        self.models=model_bridge
        self._model_binding=None
        self._model_unbinder=None
        self._model_service=None
        model_wiring=None if self.models is None else model_service_factory(self.models)
        self._model_supply=model_wiring if type(model_wiring) is ManagedModelSupply else None
        if self._model_supply is not None:
            if self._model_supply.bridge is not self.models:raise ValueError('native_trusted_supply_required')
            install_model_dispatcher(self._model_supply.dispatcher)
            self._model_service=self._model_supply.gateway
        elif model_wiring is not None:
            self._model_service,self._model_binding,dispatcher,self._model_unbinder=model_wiring
            install_model_dispatcher(dispatcher)
        public_services={key:value for key,value in services.items() if key!='_manifest_catalog'}
        governance_audit=public_services.pop('governance_audit',None)
        if self.models is not None and self._model_supply is None:
            public_services['models']=HostModelFacade(self._model_binding or 'unavailable')
        public_services.setdefault('plugin_calls',PluginCallService(lambda:self.host))
        from .call_progress import CallProgressService
        public_services.setdefault('call_progress',CallProgressService())
        public_services.setdefault('call_progress_v2',CallProgressService(version=2))
        public_services.setdefault('call_progress_v3',CallProgressService(version=3))
        interfaces=set()
        for manifest in approved.values():
            interfaces.update((parse_interfaces(manifest.metadata) or {}).get('provides',()))
        providers=public_services.pop('_cordis_providers',())
        if self._model_supply is not None:
            providers=(*providers,self._model_supply.provider)
        manifest_services=public_services.pop('_cordis_manifest_services',())
        if (not isinstance(manifest_services,(tuple,list)) or any(type(row) is not ManifestServices for row in manifest_services)
                or len({row.registration_id for row in manifest_services})!=len(manifest_services)):
            raise ValueError('invalid_manifest_service_registrations')
        self._manifest_services={row.registration_id:row for row in manifest_services}
        if (not isinstance(providers,(list,tuple)) or any(type(row) is not ServiceProvider for row in providers)
                or len({row.registration_id for row in providers})!=len(providers)
                or any(row.registration_id in approved for row in providers)):
            raise ValueError('invalid_service_provider_registrations')
        registry=catalog_for(public_services)
        for provider in (*providers,*manifest_services):
            for descriptor in provider.descriptors:
                existing=registry.descriptors.get(descriptor.interface)
                if existing is not None and existing!=descriptor:raise ServiceContractError('duplicate_service_provider')
                if descriptor.key in public_services:raise ServiceContractError('duplicate_service_key')
                if existing is None:registry.register(descriptor)
        public_services['_public_services']=registry
        self._managed_interfaces=frozenset(row.interface for provider in (*providers,*manifest_services) for row in provider.descriptors)
        self._provider_specs=providers
        registrations=[]
        entries=[]
        service_module=service_module or asset_path('cordis-bridge/python-service.mjs').as_uri()
        self._backup_parent_services={key:public_services[key] for key in
            ('backup_registry','backup_cipher','backup_identity') if key in public_services}
        self._backup_supply_services=public_services
        context_services={key:value for key,value in public_services.items()
                          if key not in {'memory_legacy_snapshot','_deployment_state','_deployment_options','_activation_preflight',
                                         'backup_registry','backup_cipher','backup_identity'}}
        self._context_services=context_services
        public_services=ManagedServices(public_services,lambda:self.executor,managed_interfaces=self._managed_interfaces)
        self._credentials=credentials
        self._activation=services.get('_activation_preflight')
        self._deployment_options=services.get('_deployment_options',{})
        self._service_module=service_module
        self._remote_ids=remote_ids
        for provider in providers:
            bound=ManagedServices(context_services,lambda:self.executor,provider.registration_id,self._managed_interfaces)
            registrations.append(provider.registration(bound))
            entries.append(provider.entry(service_module))
        for manifest in approved.values():
            if manifest.plugin_id in remote_ids:
                continue  # Keep approved catalog metadata, never create this local factory/context.
            registry.validate(manifest.metadata,interfaces,
                mode=manifest.metadata.get('hosting',{}).get('execution',{}).get('mode','in_process'))
            # Keep the existing plugin data identity; only SDK state gets a new home.
            directory=self.data_dir/manifest.plugin_id
            directory.mkdir(parents=True,exist_ok=True,mode=0o700)
            if directory.is_symlink():
                raise ValueError('native_business_directory_invalid')
            plugin_services,process_supply=self._plugin_context_services(manifest,context_services)
            context=HostContext(manifest.plugin_id,manifest.plugin_dir,directory,
                MappingProxyType({}),plugin_services,self.processes,
                manifest=manifest,credentials=credentials,workspace_dir=self.root,artifact_root=self.artifact_root)
            activation=services.get('_activation_preflight')
            required=getattr(activation,'required',None)
            selected=activation if activation is not None and (required is None or required(manifest.plugin_id)) else None
            if selected is not None and manifest.metadata.get('hosting',{}).get('execution',{}).get('mode')!='process':
                # A contradictory owner is a real registration failure, never a
                # constructor-time business import or a fabricated service.
                def reject(context):raise ValueError('activation_preflight_process_required')
                registration=python_registration(manifest,context,factory_loader=lambda _:reject)
            elif process_supply:
                # Parent-only raw supply must not pass an overridable factory hook.
                registration=NativeRuntime._registration(self,manifest,context)
            else:
                registration=self._registration(manifest,context)
            diagnostics=getattr(activation,'diagnostics',None)
            registrations.append(replace(registration,factory=_dependency_checked_factory(
                registration.factory,approved,manifest.plugin_id),
                activation_preflight=selected,
                deployment_diagnostics=(lambda owner=manifest.plugin_id, callback=diagnostics:callback(owner)) if diagnostics else None))
            entries.append(cordis_entry(manifest,service_module,managed_interfaces=self._managed_interfaces))
        self.executor=CordisPythonExecutor(registrations,authorize=authorize,
            host_authorization_verifier=host_authorization_verifier,
            fixed_reload_resolver=self._catalog_fixed_input)
        initial=self._verified_home_initial(self.sdk_state_root/'sdk-home',installation)
        entries=self._ordered_entries(entries,initial or ())
        if approved_provider_retirement is not None:
            # A proof can resume only the already verified same owned transition.
            retirement_initial=initial
            digest=hashlib.sha256(json.dumps(initial,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
            if not isinstance(approved_provider_retirement,dict) or approved_provider_retirement.get('before_initial_sha256')!=digest:
                retirement_initial=self._verified_home_initial(self.sdk_state_root/'sdk-home',installation,
                    retirement_before=True)
            retired_ids=NativeSDKProcess._provider_retirement_ids(retirement_initial,entries,approved_provider_retirement)
            if retired_ids & set(approved) or retired_ids & {row.registration_id for row in providers}:
                raise ValueError('native_provider_retirement_invalid')
        self.sdk=self._make_sdk(installation,
            self.sdk_state_root/'sdk-home',self.sdk_state_root/'workspace',executor=self.executor,product_entries=entries,models_enabled=self.models is not None,
            **({'entry':sdk_entry} if sdk_entry is not None else {}),
            **({"approved_remote_ids":remote_ids} if remote_ids else {}),
            **({"approved_provider_retirement":approved_provider_retirement} if approved_provider_retirement is not None else {}))
        self.sdk._catalog_deployment=self._startup_catalog
        if self._startup_catalog:
            candidates=self._restore_candidates(self._startup_catalog,approved)
            with self.executor._condition:
                for key,candidate in candidates.items():
                    row=self.executor._registrations[key]
                    candidate['receipt']['old_manifest_sha256']=row.source_snapshot['manifest_sha256']
                    self.executor._registrations[key]=replace(row,pending_reload=candidate)
        if self._model_supply is not None:self._model_supply.gateway.attach(self.executor)
        self.host=CordisHostFacade(self.executor,self.sdk.request,approved.get,
            manifests=approved,services=public_services,remote_ids=self._remote_ids)
        self.governance=CordisGovernanceClient(self._governance_request,manifests=approved,manifest_resolver=self.host.current_manifest,audit=governance_audit,
            entry_permission=entry_governance_permission,catalog_permission=self._catalog_permission,
            catalog_preview=self.preview_catalog_digest,catalog_apply=self.apply_catalog,
            platform_selection_preview=self.preview_platform_selection,
            platform_selection_read=lambda body, principal: {
                'binding': self.platform_selection_binding(), **self.read_platform_selection()},
            platform_selection_apply=self.apply_platform_selection)
        if self._catalog_binding and isinstance(self._deployment_options,dict):
            self._deployment_options['_trusted_catalog_provider']=lambda:self.host.manifests

    @staticmethod
    def _ordered_entries(generated, initial):
        """Keep verified identities' order, while using only current definitions."""
        ids=[row['id'] for row in initial]
        current={row['id']:row for row in generated}
        if len(ids)!=len(set(ids)) or len(current)!=len(generated):
            raise ValueError('native_home_not_owned')
        return [current[key] for key in ids if key in current]+[row for row in generated if row['id'] not in ids]

    @staticmethod
    def _verified_home_initial(home,installation,*,retirement_before=False):
        """Read only the existing owned profile and its original transition checks."""
        marker=home/'.product-native-owner.json'
        if not marker.exists():return None
        patch_path=home/'cordis.patch.yml'
        try:
            if marker.is_symlink() or patch_path.is_symlink():raise ValueError
            saved=json.loads(marker.read_text())
            owner=NativeSDKProcess._read_home_owner(marker)
            patch=json.loads(patch_path.read_text())
            if (owner.get('schema_version')!=1 or owner.get('profile')!='product-native'
                    or owner.get('installation')!=str(Path(installation).resolve())):raise ValueError
            actual=NativeSDKProcess._patch_hash(patch)
            transition=owner.get('upgrade_from_patch_sha256')
            target=deepcopy(patch)
            if transition is not None:
                control=owner.get('approved_evolution') or owner.get('approved_append')
                if not control or transition!=control.get('from_hash'):raise ValueError
                rows=NativeSDKProcess._approved_initial(target)
                if owner.get('approved_evolution') is not None:
                    desired=control['new_entries']
                else:
                    desired=rows[:len(control['old_approved_ids'])]+control['new_entries']
                next(row for block in target for row in block.get('insert',[]) if row.get('id')=='product-owned')['config']['initial']=deepcopy(desired)
                if actual not in {transition,owner.get('patch_sha256')}:raise ValueError
            if NativeSDKProcess._patch_hash(target)!=owner.get('patch_sha256'):raise ValueError
            if owner.get('approved_evolution') is not None:
                previous=NativeSDKProcess._check_evolution(owner['approved_evolution'],target,owner)
                if transition is not None and actual==transition and previous!=patch:raise ValueError
            if owner.get('approved_append') is not None:
                NativeSDKProcess._check_approved_append(owner['approved_append'],target,owner)
            journal=saved.get('approved_catalog')
            if journal is not None and journal.get('state')=='pending':
                if journal.get('request',{}).get('new_entries')!=NativeSDKProcess._approved_initial(target):raise ValueError
            if retirement_before:
                if owner.get('approved_evolution') is None:raise ValueError
                return deepcopy(NativeSDKProcess._approved_initial(previous))
            return deepcopy(NativeSDKProcess._approved_initial(target))
        except (OSError,ValueError,TypeError,KeyError,AttributeError,NativeSDKError):
            raise ValueError('native_home_not_owned') from None

    def _catalog_approved_pending(self, keys):
        """Prove inactive next-enable packages against the current durable journal."""
        with self.executor._condition:
            pending={key:(row,deepcopy(row.pending_reload)) for key in keys
                if (row:=self.executor._registrations.get(key)) is not None
                and row.pending_reload is not None and row.pending_registration is None
                and key not in self.executor._instances}
        if not pending:return {}
        journal=self.sdk._baseline_home_receipt()['journal']
        if (not journal or journal!=self.sdk._catalog_deployment or journal.get('state')!='applied'
                or journal.get('catalog')!={'path':self._catalog_binding[0],'sha256':self.catalog_sha256}):
            return {}
        packages={key:journal['packages'][key] for key in pending if key in journal.get('packages',{})}
        restored=self._restore_candidates({'packages':packages},self._approved_manifests)
        approved={}
        for key,(row,candidate) in pending.items():
            original=restored.get(key)
            if original is None:continue
            normalized=deepcopy(original)
            # Cold restoration intentionally rebinds only this previous-source field.
            normalized['receipt']['old_manifest_sha256']=row.source_snapshot['manifest_sha256']
            if candidate==original or candidate==normalized:
                approved[key]=(row,candidate)
        return approved

    def _starting_evolution_journal(self, expected):
        """Read the same applied fixed journal during this one owned startup."""
        sdk=self.sdk
        if (self.phase!='starting_sdk' or sdk._approved_evolution!=expected['evolution']
                or self._startup_catalog!=expected['journal']
                or sdk._catalog_deployment!=expected['journal']
                or self._catalog_binding!=expected['binding']
                or sdk._product_entries!=expected['entries']):
            raise NativeSDKError('native_home_not_owned')
        control=expected['evolution'];journal=expected['journal'];binding=expected['binding']
        if (type(control) is not dict or control.get('state')!='pending'
                or type(journal) is not dict or journal.get('state')!='applied'
                or binding is None or journal.get('catalog')!={'path':binding[0],'sha256':binding[1]}):
            raise NativeSDKError('native_home_not_owned')
        home=sdk.home;marker=home/'.product-native-owner.json';patch_path=home/'cordis.patch.yml'
        for name in ('.product-native-owner.json','cordis.patch.yml','product-owned.json'):
            path=home/name
            if path.is_symlink() or not path.is_file():raise NativeSDKError('native_home_not_owned')
        owner_raw=marker.read_bytes();patch_raw=patch_path.read_bytes()
        owner=sdk._read_home_owner(marker);saved=json.loads(owner_raw);patch=json.loads(patch_raw)
        roots=[row for block in patch for row in block.get('insert',[]) if row.get('id')=='product-entry']
        if (owner.get('approved_evolution')!=control or owner.get('upgrade_from_patch_sha256') is not None
                or owner.get('approved_append') is not None and owner['approved_append'].get('state')!='applied'
                or saved.get('approved_catalog')!=journal
                or owner.get('installation')!=str(sdk.installation.resolve()) or owner.get('profile')!=sdk.profile
                or owner.get('patch_sha256')!=sdk._patch_hash(patch)
                or len(roots)!=1 or roots[0].get('name')!=str(sdk._entry)
                or roots[0].get('config')!={'anchor':str(sdk.installation/'package.json'),**({'models_enabled':False} if not sdk.models_enabled else {})}
                or self._verified_home_initial(home,sdk.installation)!=expected['entries']):
            raise NativeSDKError('native_home_not_owned')
        if marker.read_bytes()!=owner_raw or patch_path.read_bytes()!=patch_raw:
            raise NativeSDKError('native_home_not_owned')
        if (self.phase!='starting_sdk' or sdk._approved_evolution!=expected['evolution']
                or self._startup_catalog!=expected['journal'] or sdk._catalog_deployment!=expected['journal']
                or self._catalog_binding!=expected['binding'] or sdk._product_entries!=expected['entries']):
            raise NativeSDKError('native_home_not_owned')
        return deepcopy(journal)

    def _committed_start_candidate(self,key):
        """Ordinary enable reuses the current verified commit, never live source."""
        starting=(self.phase=='starting_sdk' and isinstance(self.sdk._approved_evolution,dict)
                  and self.sdk._approved_evolution.get('state')=='pending')
        expected=deepcopy({'evolution':self.sdk._approved_evolution,'journal':self._startup_catalog,
            'binding':self._catalog_binding,'entries':self.sdk._product_entries}) if starting else None
        journal=(self._starting_evolution_journal(expected) if starting
                 else self.sdk._baseline_home_receipt()['journal'])
        memory=self.sdk._catalog_deployment
        if ((self._virgin_catalog_home or self._catalog_sealed_baseline) and self._startup_catalog is None
                and journal is None and memory is None):
            # An owned profile without a catalogue can start from the exact
            # launcher-verified sealed release. First adoption commits the
            # catalogue; subsequent starts must read that committed record.
            return self._sealed_core_ui_candidate(key)
        self._virgin_catalog_home=False
        binding=self._catalog_binding
        manifest=self._approved_manifests.get(key)
        if (not journal or journal.get('state')!='applied' or journal!=memory
                or binding is None or journal.get('catalog')!={'path':binding[0],'sha256':binding[1]}
                or manifest is None):
            raise ValueError('reload_candidate_invalid')
        if key not in journal.get('packages',{}):
            if (is_ui_only(manifest)
                    or self._sealed_catalog_manifests.get(key)==(manifest.plugin_dir,manifest.metadata)):
                return self._sealed_core_ui_candidate(key)
            raise ValueError('reload_candidate_invalid')
        if key in self._sealed_core_ui or key == _CORE_TASK and self._sealed_core_package is not None:
            raise ValueError('reload_candidate_invalid')
        candidate=self._restore_candidates({'packages':{key:journal['packages'][key]}},{key:manifest})[key]
        final=(self._starting_evolution_journal(expected) if starting else self.sdk._baseline_home_receipt()['journal'])
        if (final!=journal or self.sdk._catalog_deployment!=journal
                or self._catalog_binding!=binding or self._approved_manifests.get(key) is not manifest):
            raise ValueError('reload_candidate_changed')
        return candidate

    def _sealed_core_ui_candidate(self,key):
        if key == _CORE_TASK and self._sealed_core_package is not None:
            manifest=self._approved_manifests[key]
            if self._sealed_catalog_manifests.get(key)!=(manifest.plugin_dir,manifest.metadata):
                raise ValueError('reload_candidate_invalid')
            root,hashes=self._sealed_core_package
            return _prepare_sealed_task_package(self._catalog_context(manifest),manifest,root,hashes)
        if key not in self._sealed_core_ui:
            return None
        from .development_sources import manifest_source_snapshot
        from .ui_package_delta import prepare_fixed_ui_catalog
        root,files=self._sealed_core_ui[key]
        manifest=self._approved_manifests[key]
        if self._sealed_catalog_manifests.get(key)!=(manifest.plugin_dir,manifest.metadata):
            raise ValueError('reload_candidate_invalid')
        context=self._catalog_context(manifest)
        fixed,_,_=fixed_package(context,manifest=manifest,ui_only=is_ui_only(manifest))
        source=manifest_source_snapshot(manifest.metadata)
        return prepare_fixed_ui_catalog(context,manifest,{'kind':'sealed-core-ui'},source,None,
            existing_package={'fixed':fixed,'source':source,'manifest':manifest},
            ui_update={'base_package_digest':fixed['digest'],'files':files},ui_source_root=root)

    def _catalog_retained_disabled_unfixed(self,key,after,snapshot,request):
        """Prove a never-started disabled registration; never synthesize a package."""
        from .development_sources import manifest_source_snapshot
        before=self._approved_manifests.get(key)
        if (before is None or key in request['changed'] or after[key].metadata!=before.metadata
                or before.metadata.get('hosting',{}).get('execution',{}).get('mode')!='process'
                or key not in request['generations'] or request['generations'][key] is not None):
            return None
        nodes=[row for row in snapshot['nodes'] if row.get('registration_id')==key]
        if (len(nodes)!=1 or nodes[0].get('desired_enabled') is not False
                or 'execution_instance_id' not in nodes[0] or nodes[0]['execution_instance_id'] is not None):
            return None
        with self.executor._condition:
            row=self.executor._registrations.get(key)
            if (row is None or key in self.executor._instances or row.pending_reload is not None
                    or row.pending_registration is not None or not callable(row.committed_candidate)
                    or row.approved_manifest is None or row.approved_manifest.metadata!=before.metadata
                    or row.source_snapshot!=manifest_source_snapshot(before.metadata)):
                return None
        journal=self.sdk._baseline_home_receipt()['journal']
        if (not journal or journal.get('state')!='applied' or journal!=self.sdk._catalog_deployment
                or journal.get('catalog')!={'path':self._catalog_binding[0],'sha256':self.catalog_sha256}
                or type(journal.get('packages')) is not dict):
            raise ValueError('reload_candidate_invalid')
        if key in journal['packages']:return None
        return {'registration':row,'journal_sha256':hashlib.sha256(json.dumps(journal,
            ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()}

    def _catalog_fixed_input(self,key):
        """Trusted original instance or verified journal; never a request path."""
        from .process_transport import ProcessPlugin
        from .development_sources import manifest_source_snapshot
        # The SDK's original receipt validates installation/profile, all owner
        # transitions and the currently effective initial list before using data.
        journal=self.sdk._baseline_home_receipt()['journal']
        if journal is not None and (journal.get('state')!='applied'
                or journal.get('catalog')!={'path':self._catalog_binding[0],'sha256':self.catalog_sha256}):
            raise ValueError('reload_candidate_invalid')
        row=(journal or {}).get('packages',{}).get(key)
        with self.executor._condition:
            instance=self.executor._instances.get(key)
            service=instance.service if instance is not None else None
        if is_ui_only(self._approved_manifests[key]):
            if instance is not None:
                if not instance.active or instance.ui_candidate is None:raise ValueError('reload_candidate_invalid')
                candidate=instance.ui_candidate
            else:
                if row is None:raise ValueError('reload_candidate_invalid')
                candidate=row
            current=self._restore_candidates({'packages':{key:candidate}},self._approved_manifests)[key]
            if row is not None and (row['fixed']!=current['fixed'] or row['source']!=current['source']):
                raise ValueError('reload_candidate_invalid')
            return {field:current[field] for field in ('fixed','source','manifest')}
        if isinstance(service,ProcessPlugin) and service.loaded_source_snapshot() is not None:
            original=service.context.manifest
            registered=self._approved_manifests[key]
            if ({k:v for k,v in original.metadata.items() if k!='version'}!=
                    {k:v for k,v in registered.metadata.items() if k!='version'}):
                raise ValueError('reload_candidate_invalid')
            digest=service._loaded_digests.get('loaded_package_digest')
            expected=self.artifact_root/hashlib.sha256(key.encode()).hexdigest()/'loaded-code'/str(digest)
            if Path(service._fixed_process_root)!=expected:raise ValueError('reload_candidate_invalid')
            fixed,_,_=service._fixed_package(manifest=original,code_dir=expected)
            source=service.loaded_source_snapshot()
            if (fixed['digest']!=digest or Path(fixed['directory'])!=expected
                    or manifest_source_snapshot(original.metadata)!=source):
                raise ValueError('reload_candidate_invalid')
            if row is not None and (row['fixed']!=fixed or row['source']!=source):
                raise ValueError('reload_candidate_invalid')
            return {'fixed':fixed,'source':source,'manifest':original}
        if row is None:raise ValueError('reload_candidate_invalid')
        restored=self._restore_candidates({'packages':{key:row}},self._approved_manifests)[key]
        return {field:restored[field] for field in ('fixed','source','manifest')}

    @property
    def catalog_sha256(self):
        return self._catalog_binding[1] if self._catalog_binding else None

    def _plugin_context_services(self,manifest,services):
        # Ordinary and staged plugin views never retain the three raw host roots.
        projected={key:value for key,value in services.items()
                   if key not in {'backup_registry','backup_cipher','backup_identity'}}
        process_supply=False
        if manifest.metadata.get('hosting',{}).get('execution',{}).get('mode')=='process':
            from .public_services import process_bootstrap_services
            bound=process_bootstrap_services(manifest.metadata,self._backup_supply_services,self._credentials)
            keys={'backup_registry','backup_cipher'}.intersection(bound)
            if keys:
                process_supply=True
                keys.add('backup_identity')
                projected.update({key:self._backup_parent_services[key] for key in keys
                                  if key in self._backup_parent_services})
        return ManagedServices(projected,lambda:self.executor,manifest.plugin_id,self._managed_interfaces),process_supply

    def _catalog_context(self, manifest, *, staged=False):
        directory=self.data_dir/manifest.plugin_id
        directory.mkdir(parents=True,exist_ok=True,mode=0o700)
        if directory.is_symlink():raise ValueError('native_business_directory_invalid')
        services=self._context_services
        project=getattr(self._activation,'services_for',None)
        if staged and project is not None:services=project(manifest.plugin_id,services)
        plugin_services,_=self._plugin_context_services(manifest,services)
        return HostContext(manifest.plugin_id,manifest.plugin_dir,directory,
            MappingProxyType({}),plugin_services,self.processes,manifest=manifest,
            credentials=self._credentials,workspace_dir=self.root,artifact_root=self.artifact_root)

    def _restore_candidates(self,journal,manifests):
        from .development_sources import manifest_source_snapshot
        result={}
        for key,row in journal.get('packages',{}).items():
            manifest=manifests.get(key)
            if manifest is None:raise ValueError('approved_manifest_catalog_mismatch')
            expected_root=self.artifact_root/hashlib.sha256(key.encode()).hexdigest()/'loaded-code'/row['fixed']['digest']
            if (len(row['fixed']['digest'])!=64 or any(c not in '0123456789abcdef' for c in row['fixed']['digest'])
                    or Path(row['fixed']['directory'])!=expected_root):
                raise ValueError('reload_candidate_invalid')
            # A code-only reload may also advance the compatible top-level version.
            # Read that declaration from its pinned fixed package, never live source.
            from .host import parse_manifest_bytes
            from .background_snapshot import _read_source
            declaration=_read_source(expected_root,Path('plugin.json'),1024*1024)
            if hashlib.sha256(declaration).hexdigest()!=row['fixed']['files'].get('plugin.json'):
                raise ValueError('reload_candidate_invalid')
            fixed_manifest=parse_manifest_bytes(declaration,manifest.plugin_dir)
            if (fixed_manifest is None or fixed_manifest.plugin_id!=key
                    or {k:v for k,v in fixed_manifest.metadata.items() if k!='version'}!=
                       {k:v for k,v in manifest.metadata.items() if k!='version'}):
                raise ValueError('reload_candidate_invalid')
            manifest=fixed_manifest
            context=self._catalog_context(manifest)
            fixed,_,_=fixed_package(context,manifest=manifest,code_dir=Path(row['fixed']['directory']),ui_only=is_ui_only(manifest))
            expected_root=self.artifact_root/hashlib.sha256(key.encode()).hexdigest()/'loaded-code'/fixed['digest']
            if (Path(fixed['directory'])!=expected_root or fixed!=row['fixed']
                    or fixed['digest']!=row['receipt']['package_digest']):
                raise ValueError('reload_candidate_invalid')
            source=manifest_source_snapshot(manifest.metadata)
            if source!=row['source']:raise ValueError('approved_manifest_catalog_mismatch')
            result[key]={**deepcopy(row),'manifest':manifest}
        return result

    @staticmethod
    def capture_loaded_baseline(sdk,*,catalog,manifests,project_root,data_dir,artifact_root,observe,stopped):
        """Private deployment-only capture. Callbacks perform authorized live GET + OS reads.

        This is deliberately absent from host services, governance RPC and plugin APIs.
        A JSON observation alone cannot create a commit ticket.
        """
        if not isinstance(sdk,NativeSDKProcess) or sdk.pid is not None or not callable(observe) or not callable(stopped):
            raise ValueError('loaded_baseline_trusted_probe_required')
        from .manifest_catalog import read_manifest_catalog
        from types import SimpleNamespace
        selected=read_manifest_catalog(catalog['path'],catalog['sha256'],plugin_root=Path(project_root).resolve()/'plugins')
        if (set(selected)!=set(manifests) or any(selected[k].metadata!=manifests[k].metadata or selected[k].plugin_dir!=manifests[k].plugin_dir for k in selected)):
            raise ValueError('approved_manifest_catalog_mismatch')
        roots=Path(artifact_root).resolve();business=Path(data_dir).resolve()
        verifier=SimpleNamespace(artifact_root=roots,_catalog_context=lambda manifest:HostContext(
            manifest.plugin_id,manifest.plugin_dir,business/manifest.plugin_id,MappingProxyType({}),MappingProxyType({}),
            ProcessSupervisor(),manifest=manifest,workspace_dir=Path(project_root).resolve(),artifact_root=roots))
        def identity(value):
            if (type(value)is not dict or set(value)!={'pid','ppid','birth','argv_sha256','cwd'}
                    or type(value['pid'])is not int or value['pid']<=0 or type(value['ppid'])is not int or value['ppid']<1
                    or not isinstance(value['birth'],str) or not value['birth']
                    or not isinstance(value['argv_sha256'],str) or len(value['argv_sha256'])!=64
                    or any(c not in '0123456789abcdef' for c in value['argv_sha256'])
                    or not isinstance(value['cwd'],str) or not Path(value['cwd']).is_absolute()
                    or not sdk._baseline_process_alive(value['pid'])):
                raise ValueError('loaded_baseline_process_identity_invalid')
            return deepcopy(value)
        def fixed_modes(packages):
            modes={}
            for key,row in packages.items():
                fixed=row['fixed'];tree=fixed.get('files');code=fixed.get('digest')
                if (set(fixed)!={'directory','files','digest'} or type(tree)is not dict
                        or not isinstance(code,str) or len(code)!=64 or any(c not in '0123456789abcdef' for c in code)
                        or hashlib.sha256(json.dumps(tree,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()!=code):
                    raise ValueError('reload_candidate_invalid')
                root=Path(fixed['directory']);values={};actual={}
                if root!=roots/hashlib.sha256(key.encode()).hexdigest()/'loaded-code'/code or not root.is_dir():
                    raise ValueError('reload_candidate_invalid')
                for path in [root,*root.rglob('*')]:
                    mode=path.lstat().st_mode
                    if stat.S_ISLNK(mode) or not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)) or stat.S_ISREG(mode) and mode&0o222:
                        raise ValueError('loaded_baseline_fixed_mode_invalid')
                    relative=str(path.relative_to(root));values[relative]=stat.S_IMODE(mode)
                    if stat.S_ISREG(mode):
                        if path.stat().st_size>30*1024*1024:raise ValueError('reload_candidate_invalid')
                        actual[relative]=hashlib.sha256(path.read_bytes()).hexdigest()
                if actual!=tree:raise ValueError('reload_candidate_invalid')
                modes[key]=values
            return modes
        def validate(observation):
            if type(observation)is not dict or set(observation)!={'snapshot','catalog','main','native','workers'}:
                raise ValueError('loaded_baseline_observation_invalid')
            if observation['catalog']!=catalog:raise ValueError('approved_manifest_catalog_mismatch')
            if hashlib.sha256(Path(catalog['path']).read_bytes()).hexdigest()!=catalog['sha256']:
                raise ValueError('approved_manifest_catalog_mismatch')
            wire=deepcopy(observation['snapshot'])
            for node in wire.get('nodes',[]):
                if isinstance(node.get('technical_label'),str) and node['technical_label']:node['label']=node['technical_label']
            snapshot=CordisGovernanceClient.validate_snapshot(wire)
            main=identity(observation['main']);native=identity(observation['native'])
            if native['ppid']!=main['pid'] or native['cwd']!=str(sdk.workspace):raise ValueError('loaded_baseline_process_identity_invalid')
            nodes={};states=[]
            for node in snapshot['nodes']:
                key=node.get('registration_id');instance=node.get('instance')
                if key not in selected:continue
                states.append((key,node.get('desired_enabled'),node.get('execution_instance_id'),deepcopy(instance)))
                mode=selected[key].metadata.get('hosting',{}).get('execution',{}).get('mode','in_process')
                if mode=='process' and instance and instance.get('state')=='ACTIVE':
                    if key in nodes:raise ValueError('loaded_baseline_generation_invalid')
                    nodes[key]=node
            workers=observation['workers']
            if type(workers)is not dict or set(workers)!=set(nodes):raise ValueError('loaded_baseline_workers_incomplete')
            packages={};modes={}
            for key,row in workers.items():
                if type(row)is not dict or set(row)!={'identity','generation','source','fixed','loaded_package_digest'}:
                    raise ValueError('loaded_baseline_observation_invalid')
                process=identity(row['identity']);fixed=row['fixed'];node=nodes[key]
                if (row['generation']!=node.get('execution_instance_id') or not row['generation']
                        or process['ppid']!=main['pid'] or process['cwd']!=fixed.get('directory')
                        or row['loaded_package_digest']!=fixed.get('digest')):
                    raise ValueError('loaded_baseline_generation_invalid')
                packages[key]={'fixed':deepcopy(fixed),'source':deepcopy(row['source']),
                    'receipt':{'package_digest':fixed['digest']},'origin':{'kind':'loaded-baseline',
                    'runtime_id':snapshot['runtime_id'],'revision':snapshot['config_revision'],
                    'generation':row['generation'],'identity':process}}
            modes=fixed_modes(packages)
            NativeRuntime._restore_candidates(verifier,{'packages':packages},selected)
            normalized={'runtime_id':snapshot['runtime_id'],'config_revision':snapshot['config_revision'],
                'states':sorted(states,key=lambda x:x[0]),'main':main,'native':native,'workers':deepcopy(workers),'modes':modes}
            previous=sdk._baseline_home_receipt()['journal']
            if previous is not None:
                if previous.get('state')!='applied' or previous.get('catalog')!=catalog:raise ValueError('loaded_baseline_journal_conflict')
                if any(is_ui_only(selected.get(key)) for key in previous.get('packages',{})):
                    raise ValueError('ui_observation_required')
                NativeRuntime._restore_candidates(verifier,previous,selected)
                for key,row in previous.get('packages',{}).items():
                    actual=packages.get(key)
                    if actual is not None and (row['fixed']!=actual['fixed'] or row['source']!=actual['source']):
                        raise ValueError('loaded_baseline_journal_conflict')
            return normalized,packages
        home=sdk._baseline_home_receipt()
        if any(is_ui_only(selected.get(key)) for key in (home['journal'] or {}).get('packages',{})):
            raise ValueError('ui_observation_required')
        observation,packages=validate(observe())
        def verify_fixed(current_catalog,current_packages,current_home,current_observation):
            if current_catalog!=catalog or current_packages!=packages or current_home!=home or current_observation!=observation:
                raise ValueError('loaded_baseline_capture_changed')
            if hashlib.sha256(Path(catalog['path']).read_bytes()).hexdigest()!=catalog['sha256']:
                raise ValueError('approved_manifest_catalog_mismatch')
            if fixed_modes(packages)!=observation['modes']:raise ValueError('loaded_baseline_fixed_mode_invalid')
            NativeRuntime._restore_candidates(verifier,{'packages':packages},selected)
        ticket=_LoadedBaselineCapture(_BASELINE_AUTHORITY,observe=observe,stopped=stopped,validate=validate,verify_fixed=verify_fixed,
            sdk=sdk,catalog=catalog,packages=packages,observation=observation,home=home)
        ticket.recheck()
        return ticket

    @staticmethod
    def commit_loaded_baseline(ticket):
        if type(ticket)is not _LoadedBaselineCapture:raise ValueError('loaded_baseline_capture_required')
        if ticket._used or not ticket._checked or time.monotonic()-ticket._checked>120:
            raise ValueError('loaded_baseline_capture_expired')
        identities=[ticket._observation['main'],ticket._observation['native'],
                    *(row['identity'] for row in ticket._observation['workers'].values())]
        if any(ticket._sdk._baseline_process_alive(row['pid']) for row in identities):
            raise ValueError('loaded_baseline_process_live')
        if ticket._stopped(deepcopy(ticket._observation)) is not True:
            raise ValueError('loaded_baseline_stop_unconfirmed')
        # Revalidate immutable packages after stop without invoking the live probe.
        ticket._verify_fixed(ticket._catalog,ticket._packages,ticket._home,ticket._observation)
        ticket._sdk._persist_loaded_baseline(ticket._catalog,ticket._packages,ticket._home)
        ticket._used=True
        return deepcopy(ticket._sdk._catalog_deployment)

    def bind_platform_selection(self, *, backend, sdk, build_root):
        """Bind once from trusted installed-target composition, never HTTP JSON."""
        self.sdk._platform_reference(backend)
        self.sdk._platform_reference(sdk)
        path = Path(build_root)
        if (not path.is_absolute() or '..' in path.parts or not path.is_dir()
                or any(p.is_symlink() for p in (path, *path.parents))):
            raise ValueError('platform_selection_binding_invalid')
        binding = deepcopy({'backend': backend, 'sdk': sdk, 'build_root': str(path)})
        previous = getattr(self, '_platform_selection_binding', None)
        if previous is not None and previous != binding:
            raise ValueError('platform_selection_binding_changed')
        self._platform_selection_binding = binding

    def platform_selection_binding(self):
        binding = getattr(self, '_platform_selection_binding', None)
        if binding is None:
            raise ValueError('platform_selection_not_bound')
        return deepcopy(binding)

    def read_platform_selection(self):
        binding = self.platform_selection_binding()
        return self.sdk.read_platform_selection(backend=binding['backend'], sdk=binding['sdk'])

    def preview_platform_selection(self, body, principal):
        owner = CordisGovernanceClient.owner_key(principal)
        binding = self.platform_selection_binding()
        with self._catalog_lock:
            checked = self.sdk.preview_platform_selection(deepcopy(body), **binding)
            now = time.time()
            records = getattr(self, '_platform_selection_previews', {})
            records = {key: value for key, value in records.items() if value['expires_at'] > now}
            if len(records) >= 16:
                raise ValueError('platform_selection_preview_capacity')
            identity = uuid.uuid4().hex
            expires = int(now) + 300
            records[identity] = {'owner': owner, 'expires_at': expires, 'preview': deepcopy(checked), 'state': 'ready'}
            self._platform_selection_previews = records
            return {**checked, 'preview_id': identity, 'expected_revision': body['base_revision'], 'expires_at': expires}

    def apply_platform_selection(self, body, principal):
        owner = CordisGovernanceClient.owner_key(principal)
        if (type(body) is not dict or set(body) != {'preview_id', 'expected_revision'}
                or type(body['preview_id']) is not str or type(body['expected_revision']) is not int):
            raise ValueError('platform_selection_request_invalid')
        with self._catalog_lock:
            records = getattr(self, '_platform_selection_previews', {})
            record = records.get(body['preview_id'])
            if (record is None or record['owner'] != owner or record['expires_at'] <= time.time()
                    or record['preview']['request']['base_revision'] != body['expected_revision']):
                raise ValueError('preview_missing_or_expired')
            if record['state'] != 'ready':
                raise ValueError('platform_selection_already_dispatched')
            # Retain the dispatch marker even on unknown/error; never replay it.
            record['state'] = 'dispatched'
            try:
                result = self.sdk.apply_platform_selection(record['preview'], **self.platform_selection_binding())
            except BaseException:
                record['state'] = 'unknown'
                raise
            record.update(state='completed', result=deepcopy(result))
            return deepcopy(result)

    def preview_catalog_digest(self,body,principal):
        """Existing authenticated control door selects only a digest-named artifact.

        The operator stages <sha256>.json beside the already bound catalog.
        Requests never select a filesystem path, root, service or module.
        """
        CordisGovernanceClient.owner_key(principal,permission=self._catalog_permission)
        if self._catalog_binding is None:raise ValueError('trusted_catalog_binding_required')
        required={'expected_catalog_sha256','target_catalog_sha256'}
        if (not isinstance(body,dict) or not required<=set(body) or set(body)-required-{'existing_package_source','ui_updates'}
                or body.get('existing_package_source') not in (None,'current_fixed','changed_workspace','current_fixed_ui')):
            raise ValueError('approved_manifest_catalog_invalid')
        for value in (body[key] for key in required):
            if not isinstance(value,str) or len(value)!=64 or any(c not in '0123456789abcdef' for c in value):
                raise ValueError('approved_manifest_catalog_invalid')
        path=Path(self._catalog_binding[0]).parent/(body['target_catalog_sha256']+'.json')
        return self.preview_catalog(path,body['target_catalog_sha256'],principal,
            expected_catalog_sha256=body['expected_catalog_sha256'],
            existing_package_source=body.get('existing_package_source'),ui_updates=body.get('ui_updates'))

    def _approved_catalog_package(self,digest,key):
        try:
            result=self._catalog_package_for(digest,key)
            if result is None:raise LookupError
            directory,expected=result
            path=Path(directory)
            if (not path.is_absolute() or path!=path.resolve(strict=True) or not path.is_dir()
                    or not isinstance(expected,str) or len(expected)!=64
                    or any(c not in '0123456789abcdef' for c in expected)):
                raise ValueError
            return path,expected
        except LookupError:
            raise ValueError('approved_catalog_package_required') from None
        except (OSError,RuntimeError,ValueError,TypeError):
            raise ValueError('approved_catalog_package_mismatch') from None

    def preview_catalog(self,catalog_path,catalog_sha256,principal,*,expected_catalog_sha256,existing_package_source=None,ui_updates=None):
        from .manifest_catalog import read_manifest_catalog
        owner=CordisGovernanceClient.owner_key(principal,permission=self._catalog_permission)
        if existing_package_source not in (None,'current_fixed','changed_workspace','current_fixed_ui'):raise ValueError('approved_manifest_catalog_invalid')
        pinned=self._catalog_package_for is not None
        if pinned and existing_package_source is not None:
            raise ValueError('approved_catalog_package_required')
        if existing_package_source == 'current_fixed_ui':
            from .ui_package_delta import validate_ui_updates
            validate_ui_updates(ui_updates)
        elif ui_updates is not None:
            raise ValueError('ui_delta_invalid')
        with self._catalog_lock:
            if self.phase!='running' or self._catalog_binding is None:
                raise ValueError('trusted_catalog_binding_required')
            if expected_catalog_sha256!=self.catalog_sha256:raise ValueError('catalog_revision_conflict')
            if Path(catalog_path).parent!=Path(self._catalog_binding[0]).parent:
                raise ValueError('approved_manifest_catalog_invalid')
            after=read_manifest_catalog(catalog_path,catalog_sha256,plugin_root=self._catalog_plugin_root)
            before=self._approved_manifests
            if not set(before)<=set(after):raise ValueError('catalog_withdrawal_requires_explicit_retirement')
            if any(after[k].plugin_dir!=before[k].plugin_dir for k in before):raise ValueError('approved_manifest_identity_required')
            changed=[key for key,value in after.items() if key not in before or value.metadata!=before[key].metadata]
            if existing_package_source == 'current_fixed_ui':
                if (catalog_sha256 != expected_catalog_sha256 or set(after) != set(before)
                        or changed or not set(ui_updates) <= set(before)):
                    raise ValueError('ui_delta_invalid')
                changed = list(ui_updates)
            if not changed:raise ValueError('catalog_unchanged')
            if self._catalog_protected_ids.intersection(changed):raise ValueError('catalog_core_protected')
            if set(changed)&set(self._remote_ids):raise ValueError('native_registration_not_deployed')
            interfaces={name for m in after.values() for name in (parse_interfaces(m.metadata) or {}).get('provides',())}
            registry=catalog_for(self.host.services)
            for m in after.values():registry.validate(m.metadata,interfaces,mode=m.metadata.get('hosting',{}).get('execution',{}).get('mode','in_process'))
            validate_dependency_cycles(after)
            snapshot=self._governance_request('governance.snapshot',{})
            identity=uuid.uuid4().hex
            binding={'preview_id':identity,'owner':owner,'runtime_id':snapshot['runtime_id'],
                'revision':snapshot['config_revision'],'expires':int(time.time()*1000)+60000,
                'old_catalog_sha256':self.catalog_sha256,'new_catalog_sha256':catalog_sha256}
            old_entries=deepcopy(self.sdk._product_entries)
            old_by_id={row['id']:row for row in old_entries}
            new_entries=[deepcopy(row) for row in old_entries if row["id"] in {p.registration_id for p in self._provider_specs}]
            for m in after.values():
                if m.plugin_id in self._remote_ids:continue
                row=cordis_entry(m,self._service_module,managed_interfaces=self._managed_interfaces)
                if m.plugin_id in old_by_id:row['disabled']=old_by_id[m.plugin_id].get('disabled',False)
                new_entries.append(row)
            new_entries=self._ordered_entries(new_entries,old_entries)
            if [row['id'] for row in new_entries if row['id'] in old_by_id]!=list(old_by_id):
                raise ValueError('approved_catalog_order_changed')
            added=[row['id'] for row in new_entries if row['id'] not in old_by_id]
            if added and [row['id'] for row in new_entries[-len(added):]]!=added:
                raise ValueError('approved_catalog_order_changed')
            request={'migration_id':identity,'old_entries':old_entries,'new_entries':new_entries,
                'expected_revision':snapshot['config_revision'],'runtime_id':snapshot['runtime_id'],
                'owner':owner,'expires':binding['expires'],'changed':changed,
                'old_catalog_sha256':self.catalog_sha256,'new_catalog_sha256':catalog_sha256}
            native=self.sdk.preview_catalog(request)
            affected=native['affected'];generations=native['generations']
            if self._catalog_protected_ids.intersection(affected):raise ValueError('catalog_core_protected')
            for key in affected:
                current=self.executor.source_snapshot(key)['instance_id'] if key in self.executor._registrations else None
                if current!=generations[key]:raise ValueError('runtime_changed_since_preview')
            request.update(affected=affected,generations=generations)
            manifest_affected=[key for key in affected if key in after]
            retained={}
            if pinned or existing_package_source in ('current_fixed','changed_workspace','current_fixed_ui'):
                for key in manifest_affected:
                    proof=self._catalog_retained_disabled_unfixed(key,after,snapshot,request)
                    if proof is not None:
                        if ui_updates is not None and key in ui_updates:raise ValueError('ui_delta_invalid')
                        retained[key]=proof
            manifest_affected=[key for key in manifest_affected if key not in retained]
            for key in manifest_affected:
                m=after[key]
                if m.metadata.get('hosting',{}).get('execution',{}).get('mode','in_process')!='process' and m.interface_mode!='config_only':
                    raise ValueError('catalog_in_process_update_unsupported')
            fixed_inputs={key:self._catalog_fixed_input(key) for key in manifest_affected
                if (pinned and key not in changed or existing_package_source in ('current_fixed','current_fixed_ui')
                    or existing_package_source=='changed_workspace' and key not in changed)
                and key in before and (after[key].interface_mode!='config_only' or is_ui_only(after[key]))}
            if existing_package_source is not None:
                binding['existing_package_source']=existing_package_source
                if ui_updates is not None:binding['ui_updates']=deepcopy(ui_updates)
                binding['fixed_sources']={key:{'package_digest':value['fixed']['digest'],
                    'manifest_sha256':value['source']['manifest_sha256']} for key,value in fixed_inputs.items()}
            candidates={}
            for key in manifest_affected:
                m=after[key]
                if m.interface_mode=='config_only' and not is_ui_only(m):continue
                old=self.executor.source_snapshot(key)['registered'] if key in self.executor._registrations else None
                if existing_package_source == 'current_fixed_ui':
                    from .ui_package_delta import prepare_fixed_ui_catalog
                    candidates[key]=prepare_fixed_ui_catalog(self._catalog_context(m),m,binding,old,generations[key],
                        existing_package=fixed_inputs.get(key),ui_update=ui_updates.get(key))
                else:
                    approved_source=self._approved_catalog_package(catalog_sha256,key) if pinned and key in changed else None
                    candidates[key]=prepare_fixed_catalog(self._catalog_context(m),m,binding,old,generations[key],
                        existing_package=fixed_inputs.get(key),approved_source=approved_source,ui_only=is_ui_only(m))
            self._catalog_previews={key:value for key,value in self._catalog_previews.items() if value['binding']['expires']>time.time()*1000}
            if len(self._catalog_previews)>=16:raise ValueError('catalog_preview_capacity')
            self._catalog_previews[identity]={'binding':binding,'manifests':after,'candidates':candidates,
                'request':request,'catalog':{'path':str(Path(catalog_path)),'sha256':catalog_sha256},
                'fixed_inputs':fixed_inputs,'manifest_affected':manifest_affected,'retained_disabled_unfixed':retained}
            return {'preview_id':identity,'config_revision':snapshot['config_revision'],'runtime_id':snapshot['runtime_id'],
                'affected':affected,'changed':changed,'old_catalog_sha256':self.catalog_sha256,
                'new_catalog_sha256':catalog_sha256,'expires':binding['expires'],
                'staged_manifest_ids':list(manifest_affected),'retained_disabled_unfixed_ids':list(retained)}

    def apply_catalog(self,preview_id,principal,*,expected_revision):
        try:preview_id=uuid.UUID(str(preview_id)).hex
        except (ValueError,TypeError,AttributeError):raise ValueError('preview_missing_or_expired') from None
        from .manifest_catalog import read_manifest_catalog
        owner=CordisGovernanceClient.owner_key(principal,permission=self._catalog_permission)
        with self._catalog_lock:
            plan=self._catalog_previews.get(preview_id)
            if not plan or plan['binding']['owner']!=owner or plan['binding']['expires']<=time.time()*1000:
                raise ValueError('preview_missing_or_expired')
            binding=plan['binding'];request=plan['request'];after=plan['manifests']
            if expected_revision!=binding['revision'] or self.catalog_sha256!=binding['old_catalog_sha256']:
                raise ValueError('configuration_revision_conflict')
            snapshot=self._governance_request('governance.snapshot',{})
            if snapshot['config_revision']!=expected_revision:raise ValueError('configuration_revision_conflict')
            if snapshot['runtime_id']!=binding['runtime_id']:raise ValueError('runtime_changed_since_preview')
            for key,original in plan['retained_disabled_unfixed'].items():
                current=self._catalog_retained_disabled_unfixed(key,after,snapshot,request)
                if (current is None or current['registration'] is not original['registration']
                        or current['journal_sha256']!=original['journal_sha256']):
                    raise ValueError('reload_candidate_changed')
            # Recheck declared bytes and package bytes before staging. Once staged,
            # every native register consumes these immutable candidates only.
            verified=read_manifest_catalog(plan['catalog']['path'],plan['catalog']['sha256'],plugin_root=self._catalog_plugin_root)
            if any(verified[k].metadata!=after[k].metadata for k in after):raise ValueError('reload_candidate_invalid')
            for key,candidate in plan['candidates'].items():
                original=plan.get('fixed_inputs',{}).get(key)
                current_input=self._catalog_fixed_input(key) if original is not None else None
                if original is not None and (current_input['fixed']!=original['fixed'] or current_input['source']!=original['source']):
                    raise ValueError('reload_candidate_invalid')
                old_source=self.executor.source_snapshot(key)['registered'] if key in self.executor._registrations else None
                if binding.get('existing_package_source') == 'current_fixed_ui':
                    from .ui_package_delta import prepare_fixed_ui_catalog
                    current=prepare_fixed_ui_catalog(self._catalog_context(after[key]),after[key],binding,
                        old_source,request['generations'][key],existing_package=current_input,
                        ui_update=binding['ui_updates'].get(key))
                else:
                    approved_source=(self._approved_catalog_package(plan['catalog']['sha256'],key)
                        if self._catalog_package_for is not None and key in request['changed'] else None)
                    current=prepare_fixed_catalog(self._catalog_context(after[key]),after[key],binding,
                        old_source,request['generations'][key],existing_package=current_input,
                        approved_source=approved_source,ui_only=is_ui_only(after[key]))
                if current['receipt']!=candidate['receipt']:raise ValueError('reload_candidate_invalid')
            stage=getattr(self._activation,'stage_catalog',None)
            finish=getattr(self._activation,'finish_catalog',None)
            if stage is not None:stage(after)
            committed=False
            uncertain=False
            try:
                registrations=[]
                for key in plan['manifest_affected']:
                    context=self._catalog_context(after[key],staged=True)
                    process_supply=(after[key].metadata.get('hosting',{}).get('execution',{}).get('mode')=='process'
                        and any(name in context.services._services for name in ('backup_registry','backup_cipher')))
                    registration=(NativeRuntime._registration(self,after[key],context) if process_supply
                                  else self._registration(after[key],context))
                    activation=self._activation
                    required=getattr(activation,'required',None)
                    selected=activation if activation is not None and (required is None or required(key)) else None
                    diagnostics=getattr(activation,'diagnostics',None)
                    registrations.append(replace(registration,factory=_dependency_checked_factory(registration.factory,after,key),
                        activation_preflight=selected,
                        deployment_diagnostics=(lambda owner=key, callback=diagnostics:callback(owner)) if diagnostics else None))
                self.executor.stage_catalog(registrations,plan['candidates'],request['generations'],
                    approved_pending=self._catalog_approved_pending(plan['manifest_affected']))
                self._catalog_previews.pop(preview_id)
                packages={key:{field:deepcopy(value) for field,value in row.items() if field!='manifest'} for key,row in plan['candidates'].items()}
                packages={**(self.sdk._catalog_deployment or {}).get('packages',{}),**packages}
                journal={'state':'pending','catalog':plan['catalog'],'previous_catalog':{'path':self._catalog_binding[0],'sha256':self.catalog_sha256},
                    'request':deepcopy(request),'packages':packages}
                try:result=self.sdk.deploy_catalog(request,journal)
                except BaseException:
                    if getattr(self.sdk,'_catalog_dispatch_started',False):
                        uncertain=True;self.phase='catalog_result_unknown'
                    raise
                if result.get('adopted') is True and result.get('persisted') is True:
                    self._approved_manifests.update(after)
                    self._catalog_binding=(plan['catalog']['path'],plan['catalog']['sha256'])
                    self._virgin_catalog_home=False
                    committed=True
                elif getattr(self.sdk,'_catalog_dispatch_started',False):
                    uncertain=True;self.phase='catalog_recovery_required'
                return result
            finally:
                if not uncertain:
                    self.executor.finish_catalog(request['affected'],committed=committed)
                    if finish is not None:finish(committed=committed)
                    if committed:
                        published=self._deployment_options.get('_catalog_published')
                        if callable(published):published(self.host.manifests)

    def _governance_request(self,method,params):
        if (self._catalog_package_for is not None
                and method in {'governance.preview','governance/preview'}
                and params.get('request',{}).get('operation')=='reload'):
            raise NativeSDKError('approved_catalog_package_required')
        # Serialize approved catalog publication with a successful ordinary reload's
        # durable code receipt. Preview/failed/unknown applications never advance it.
        with self._catalog_lock if method in {'governance.apply','governance/apply'} else nullcontext():
            result=self.sdk.request(method,params)
            if (method in {'governance.apply','governance/apply'} and self._catalog_binding
                    and isinstance(result,dict) and result.get('application')=='applied'):
                preview_id=params.get('request',{}).get('preview_id')
                packages={}
                with self.executor._condition:
                    for key,instance in self.executor._instances.items():
                        service=instance.service
                        ui_only=is_ui_only(self._approved_manifests.get(key))
                        candidate=instance.ui_candidate if ui_only else getattr(service,'_reload_candidate',None)
                        if not candidate or candidate.get('binding',{}).get('preview_id')!=preview_id:continue
                        binding=candidate['binding']
                        if (not instance.active or instance.starting or instance.disposing
                                or instance.disposal_failed or binding.get('owner')!=params.get('owner_key')
                                or key not in self._approved_manifests
                                or {k:v for k,v in candidate['manifest'].metadata.items() if k!='version'}!=
                                   {k:v for k,v in self._approved_manifests[key].metadata.items() if k!='version'}
                                or binding.get('revision')!=params['request'].get('expected_revision')
                                or binding.get('runtime_id')!=result.get('snapshot',{}).get('runtime_id')
                                or (instance.source_snapshot!=candidate['source'] if ui_only else service.loaded_source_snapshot()!=candidate['source'])
                                or (instance.ui_candidate!=candidate if ui_only else getattr(service,'_loaded_digests',{}).get('loaded_package_digest')!=candidate['fixed']['digest'])):
                            raise ValueError('reload_candidate_invalid')
                        packages[key]={field:deepcopy(value) for field,value in candidate.items() if field!='manifest'}
                if packages:
                    self.sdk.persist_reload_packages({'path':self._catalog_binding[0],'sha256':self._catalog_binding[1]},packages)
                    self._virgin_catalog_home=False
        snapshots=[result] if isinstance(result,dict) and isinstance(result.get('nodes'),list) else []
        if isinstance(result,dict) and isinstance(result.get('snapshot'),dict):snapshots.append(result['snapshot'])
        for snapshot in snapshots:
            from .runtime_layers import loaded_packages
            snapshot['runtime_packages']=loaded_packages()
            for node in snapshot.get('nodes',[]):
                owner=node.get('registration_id')
                if owner not in self.executor._registrations:continue
                facts=self.executor.source_snapshot(owner)
                if 'deployment' in facts:node['deployment']=facts['deployment']
                with self.executor._condition:
                    instance=self.executor._instances.get(owner)
                    packages=getattr(instance.service,'_runtime_packages',None) if instance else None
                    if packages is not None:node['runtime_packages']=deepcopy(packages)
        return result

    def _registration(self,manifest,context):
        # Keep lifecycle/manifest-service wrapping, only select the existing pipe factory.
        process_supply=(manifest.metadata.get('hosting',{}).get('execution',{}).get('mode')=='process'
            and any(key in context.services._services for key in ('backup_registry','backup_cipher')))
        if process_supply:
            from .process_transport import create_process_plugin
            registration=python_registration(manifest,context,factory_loader=lambda _:create_process_plugin)
        else:
            registration=python_registration(manifest,context)
        if is_ui_only(manifest):registration=replace(registration,reload_context=context)
        if (self._catalog_binding is not None
                and (manifest.metadata.get('hosting',{}).get('execution',{}).get('mode')=='process' or is_ui_only(manifest))):
            registration=replace(registration,committed_candidate=lambda:self._committed_start_candidate(manifest.plugin_id))
        provider=self._manifest_services.get(manifest.plugin_id)
        if provider is None:return registration
        declarations=parse_interfaces(manifest.metadata) or {'provides':()}
        if (manifest.metadata.get('hosting',{}).get('execution',{}).get('mode')!='process'
                or set(declarations['provides'])!={row.interface for row in provider.descriptors}):
            raise ValueError('fixed_process_provider_declaration_required')
        return replace(registration,operations=frozenset(),provided_services=provider.descriptors,
            service_exports=lambda owner:provider.factory(owner,lambda:self.host))

    @staticmethod
    def _make_sdk(*args,**kwargs):
        return NativeSDKProcess(*args,**kwargs)

    def start(self,*,timeout_s=180):
        if isinstance(timeout_s,bool) or not isinstance(timeout_s,(int,float)) or not math.isfinite(timeout_s) or not 0<timeout_s<=3600:
            raise NativeSDKError('native_invalid_timeout')
        if self.phase=='running':return
        if self.phase!='stopped':raise NativeSDKError('native_runtime_not_stopped')
        deadline=time.monotonic()+timeout_s
        try:
            self.phase='starting_model'
            if self.models is not None and self._model_supply is None:self.models.start()
            self.phase='starting_sdk'
            remaining=deadline-time.monotonic()
            if remaining<=0:raise NativeSDKError('native_start_timeout')
            self.sdk.start(timeout_s=remaining)
            remaining=deadline-time.monotonic()
            if remaining<=0:raise NativeSDKError('native_start_timeout')
            receipt=self.sdk.settle_startup(timeout_s=remaining)
            if not isinstance(receipt,dict) or type(receipt.get('settled')) is not bool:
                raise NativeSDKError('native_invalid_startup_observation')
            snapshot=CordisGovernanceClient.validate_snapshot(receipt.get('snapshot'))
            roots=[node for node in snapshot['nodes'] if node.get('read_only_reason')=='product_root_protected']
            if len(roots)!=1 or (roots[0].get('instance') or {}).get('state')!='ACTIVE':
                raise NativeSDKError('native_owned_context_failed')
            if self._catalog_binding:
                published=self._deployment_options.get('_catalog_published')
                if callable(published):published(self.host.manifests)
            self.phase='running'
        except BaseException:
            try:self.close()
            except BaseException:pass  # Preserve the original trusted-startup failure.
            self.phase='failed'
            raise

    def status(self):
        return {'phase':self.phase,'models':(self._model_supply.gateway.health() if self._model_supply is not None else self.models.health() if self.models is not None else {'state':'unavailable'}),'plugins':self.host.status(),
                'native':{'pid':self.sdk.pid}}

    def close(self):
        try:
            stopped=self.sdk.close()
            if not isinstance(stopped,dict) or stopped.get('stopped') is not True or self.sdk.pid is not None:
                raise NativeSDKError('native_process_shutdown_incomplete')
        except BaseException:
            self.phase='failed'
            raise
        else:self.phase='stopped'
        finally:
            try:
                if self._model_supply is not None:self._model_supply.gateway.close_host()
                elif self.models is not None:self.models.close()
            except BaseException:
                self.phase='failed'
                raise
            finally:
                if self._model_unbinder and self._model_binding:
                    self._model_unbinder(self._model_binding)
                    self._model_binding=None



class NativeModelBridge(ProductModelBridge):
    """Same existing private model bridge, with packaged startup assets."""
    def __init__(self,project_root,processes,*,env_provider=None):
        super().__init__(project_root,processes,env_provider=env_provider,
                         entry=asset_path('model-bridge/bin/model-bridge.mjs'))
