"""One SDK composition, with Cordis-owned Python lifecycle and trusted models."""
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
import time
import math
import hashlib
import base64
import json
import os
import tempfile
import threading
import uuid
import stat
from datetime import datetime
import re
from copy import deepcopy
from contextlib import nullcontext

from dsh_plugin_runtime.cordis_catalog import cordis_entry, python_registration
from dsh_plugin_runtime.cordis_executor import CordisPythonExecutor
from dsh_plugin_runtime.cordis_host import CordisHostFacade
from dsh_plugin_runtime.cordis_governance_client import CordisGovernanceClient, CordisControlError, CORDIS_CONTROL_ERROR_STATUS
from dsh_plugin_runtime.host import HostContext, HostError
from dsh_plugin_runtime.model_service import HostModelFacade, install_model_dispatcher, ManagedModelSupply
from dsh_plugin_runtime.processes import ProcessSupervisor
from dsh_plugin_runtime.product import ProductModelBridge
from .configuration_projections import validate_projection_providers
from dsh_plugin_runtime.public_services import catalog_for, parse_interfaces, parse_optional_dependencies, validate_dependency_cycles, ManagedServices, ServiceProvider, ManifestServices, ServiceContractError
from dsh_plugin_runtime.source_guard import SourceProtectionPolicy, set_policy
from .native_process import NativeSDKProcess, NativeSDKError
from .native_assets import asset_path
from .plugin_calls import PluginCallService
from .ui_assets import is_nonexecuting_publication
from .process_transport import fixed_package, prepare_current_fixed_reload, prepare_fixed_catalog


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


class NativeRuntime:
    def __init__(self,project_root,data_dir,*,installation,manifests,services,credentials,
                 model_bridge,model_service_factory,authorize,source_policy=None,
                 processes=None,service_module=None,host_authorization_verifier=None,
                 sdk_state_root=None, approved_remote_ids=(), approved_provider_retirement=None):
        approved=manifests if isinstance(manifests,dict) else dict(manifests)
        self._catalog_binding=services.get('_manifest_catalog')
        self._initial_catalog_dir=None
        self.market_import_root=Path(project_root).resolve()/'.dsh-market-imports'
        self.market_catalog_root=Path(data_dir).resolve()/'market-installs'/'catalogs'
        self._catalog_lock=threading.RLock()
        self._catalog_previews={}
        self._retirement_previews={}
        self._startup_catalog=None
        self._virgin_catalog_home=False
        if self._catalog_binding is not None:
            from .manifest_catalog import read_manifest_catalog
            path,digest=self._catalog_binding
            selected=read_manifest_catalog(path,digest,plugin_root=Path(project_root).resolve()/'plugins',
                                           managed_root=self.market_import_root)
            if set(selected)!=set(approved) or any(selected[k].metadata!=approved[k].metadata or selected[k].plugin_dir!=approved[k].plugin_dir for k in selected):
                raise ValueError('approved_manifest_catalog_mismatch')
            self._catalog_binding=(str(Path(path).resolve()),digest)
            self._initial_catalog_dir=Path(self._catalog_binding[0]).parent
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
                    if Path(target['path']).parent not in {self._initial_catalog_dir,self.market_catalog_root}:
                        raise ValueError('approved_manifest_catalog_invalid')
                    selected=read_manifest_catalog(target['path'],target['sha256'],plugin_root=Path(project_root).resolve()/'plugins',
                                                   managed_root=self.market_import_root)
                    if set(saved.get('withdrawn',())).intersection(selected):
                        raise ValueError('native_home_not_owned')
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
            required=False
            for manifest in approved.values():
                hosting=manifest.metadata.get('hosting',{})
                consumes=(parse_interfaces(manifest.metadata) or {}).get('consumes',())
                optional=parse_optional_dependencies(manifest.metadata)['plugins']
                required = required or hosting.get('ai_uses') is not None or any(
                    interface.startswith(('platform.models.','platform.tasks.')) for interface in consumes)
                required = required or any(dependency not in approved and dependency not in optional
                    for dependency in manifest.dependencies)
            if model_service_factory is not None or model_keys.intersection(services) or required:
                raise ValueError('native_trusted_supply_required')
        elif (not callable(model_service_factory) or any(
                not callable(getattr(model_bridge,key,None)) for key in ('start','close','health'))):
            raise ValueError('native_trusted_supply_required')
        self.root=Path(project_root).resolve()
        self.data_dir=Path(data_dir).resolve()
        self._business_data_roots=self._trusted_business_roots(services)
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
        public_services={key:value for key,value in services.items()
                         if key not in {'_manifest_catalog','_plugin_data_roots'}}
        governance_audit=public_services.pop('governance_audit',None)
        self._governance_audit=governance_audit
        self._submission_started_at=None
        self._submission_ready_runtime=None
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
            directory=self._business_directory(manifest.plugin_id)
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
        if (self._startup_catalog or {}).get('state')=='applied':
            # An applied catalog may change a package default while keeping the
            # owned Cordis declaration. Use the same defaults as live adoption.
            owned_entries={row['id']:row for row in initial or ()}
            for row in entries:
                if row['id'] in owned_entries:
                    row['disabled']=owned_entries[row['id']].get('disabled',False)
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
            self.executor.publish_localization_candidates(candidates)
        if self._model_supply is not None:self._model_supply.gateway.attach(self.executor)
        self.host=CordisHostFacade(self.executor,self.sdk.request,approved.get,
            manifests=approved,services=public_services,remote_ids=self._remote_ids,
            withdrawn_plugin_ids=self.withdrawn_plugin_ids)
        self.governance=CordisGovernanceClient(self._governance_request,manifests=approved,manifest_resolver=self.host.current_manifest,audit=governance_audit,
            catalog_preview=self.preview_catalog_digest,catalog_apply=self.apply_catalog,
            retirement_preview=self._preview_retirement,retirement_apply=self._apply_retirement,
            submission_withdraw=self._withdraw_governance_submission,submission_lock=self._catalog_lock,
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

    def _starting_catalog_journal(self, expected):
        """Read the pinned journal during the matching owned startup."""
        sdk=self.sdk
        control=expected['evolution'];journal=expected['journal'];binding=expected['binding']
        replay=expected['replay']

        def matches_current_start():
            return (self.phase=='starting_sdk' and sdk._approved_evolution==control
                    and sdk._approved_append==expected['append']
                    and self._startup_catalog==sdk._catalog_deployment==journal
                    and self._catalog_binding==binding and sdk._product_entries==expected['entries']
                    and (replay is None or self.executor._catalog_commit is replay))

        if (not matches_current_start() or type(journal) is not dict or binding is None
                or journal.get('catalog')!={'path':binding[0],'sha256':binding[1]}):
            raise NativeSDKError('native_home_not_owned')
        if replay is not None:
            request=journal.get('request')
            scope,commit_binding,_=replay
            if (journal.get('state')!='pending' or type(request) is not dict
                    or request.get('affected')!=scope or request.get('migration_id')!=commit_binding['preview_id']
                    or request.get('owner')!=commit_binding['owner']
                    or request.get('new_catalog_sha256')!=binding[1]
                    or request.get('new_entries')!=expected['entries']):
                raise NativeSDKError('native_home_not_owned')
        elif (type(control) is not dict or control.get('state')!='pending'
                or journal.get('state')!='applied'
                or expected['append'] is not None and expected['append'].get('state')!='applied'):
            raise NativeSDKError('native_home_not_owned')

        home=sdk.home;marker=home/'.product-native-owner.json';patch_path=home/'cordis.patch.yml'
        for name in ('.product-native-owner.json','cordis.patch.yml','product-owned.json'):
            path=home/name
            if path.is_symlink() or not path.is_file():raise NativeSDKError('native_home_not_owned')
        owner_raw=marker.read_bytes();patch_raw=patch_path.read_bytes()
        owner=sdk._read_home_owner(marker);saved=json.loads(owner_raw);patch=json.loads(patch_raw)
        roots=[row for block in patch for row in block.get('insert',[]) if row.get('id')=='product-entry']
        if (owner.get('approved_evolution')!=control or owner.get('approved_append')!=expected['append']
                or owner.get('upgrade_from_patch_sha256') is not None
                or saved.get('approved_catalog')!=journal
                or owner.get('installation')!=str(sdk.installation.resolve()) or owner.get('profile')!=sdk.profile
                or owner.get('patch_sha256')!=sdk._patch_hash(patch)
                or len(roots)!=1 or roots[0].get('name')!=str(sdk._entry)
                or roots[0].get('config')!={'anchor':str(sdk.installation/'package.json'),**({'models_enabled':False} if not sdk.models_enabled else {})}
                or self._verified_home_initial(home,sdk.installation)!=expected['entries']):
            raise NativeSDKError('native_home_not_owned')
        if marker.read_bytes()!=owner_raw or patch_path.read_bytes()!=patch_raw or not matches_current_start():
            raise NativeSDKError('native_home_not_owned')
        return deepcopy(journal)

    def _committed_start_candidate(self,key):
        """Ordinary enable reuses the current verified commit, never live source."""
        expected=None
        if self.phase=='starting_sdk':
            commit=self.executor._catalog_commit
            # Cordis may activate this owner a second time while replaying the
            # same pending deployment, after consuming its first staged package.
            replay=commit if (commit is not None and key in commit[0]
                and (self._startup_catalog or {}).get('state')=='pending') else None
            if replay is not None or (self.sdk._approved_evolution or {}).get('state')=='pending':
                expected=deepcopy({'evolution':self.sdk._approved_evolution,'append':self.sdk._approved_append,
                    'journal':self._startup_catalog,'binding':self._catalog_binding,'entries':self.sdk._product_entries})
                expected['replay']=replay
        journal=(self._starting_catalog_journal(expected) if expected is not None
                 else self.sdk._baseline_home_receipt()['journal'])
        memory=self.sdk._catalog_deployment
        if (self._virgin_catalog_home and self._startup_catalog is None
                and journal is None and memory is None):
            return None  # Existing first deployment into a genuinely new HOME.
        self._virgin_catalog_home=False
        binding=self._catalog_binding
        manifest=self._approved_manifests.get(key)
        allowed_state='pending' if expected is not None and expected['replay'] is not None else 'applied'
        if (not journal or journal.get('state')!=allowed_state or journal!=memory
                or binding is None or journal.get('catalog')!={'path':binding[0],'sha256':binding[1]}
                or manifest is None):
            raise ValueError('reload_candidate_invalid')
        if key not in journal.get('packages',{}):
            if is_nonexecuting_publication(manifest):return None
            raise ValueError('reload_candidate_invalid')
        candidate=self._restore_candidates({'packages':{key:journal['packages'][key]}},{key:manifest})[key]
        final=(self._starting_catalog_journal(expected) if expected is not None
               else self.sdk._baseline_home_receipt()['journal'])
        if (final!=journal or self.sdk._catalog_deployment!=journal
                or self._catalog_binding!=binding or self._approved_manifests.get(key) is not manifest):
            raise ValueError('reload_candidate_changed')
        return candidate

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
        if is_nonexecuting_publication(self._approved_manifests[key]):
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

    def withdrawn_plugin_ids(self):
        """Project the validated, committed catalog for this runtime."""
        with self._catalog_lock:
            journal=self.sdk._catalog_deployment
            if journal is None:
                return frozenset()
            if (journal.get('state')!='applied' or self._catalog_binding is None
                    or journal.get('catalog')!={'path':self._catalog_binding[0],'sha256':self.catalog_sha256}):
                raise NativeSDKError('native_catalog_observation_unavailable')
            return frozenset(journal.get('withdrawn', ()))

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

    @staticmethod
    def _trusted_business_roots(services):
        roots=services.get('_plugin_data_roots')
        if roots is None:
            paths=services.get('plugin_paths',{})
            if type(paths) is not dict:raise ValueError('native_business_directory_invalid')
            roots={plugin:value['data_root'] for plugin,value in paths.items()
                   if type(value) is dict and 'data_root' in value}
        if type(roots) is not dict:raise ValueError('native_business_directory_invalid')
        return dict(roots)

    def _business_directory(self, plugin_id):
        """Host-only existing-store binding; never accepted from a plugin call."""
        roots=getattr(self,'_business_data_roots',{})
        if plugin_id not in roots:
            directory=self.data_dir/plugin_id
        else:
            raw=roots[plugin_id]
            if not isinstance(raw,(str,Path)):
                raise ValueError('native_business_directory_invalid')
            directory=Path(raw)
            if (not directory.is_absolute() or '..' in directory.parts
                    or directory in (self.root,self.data_dir)
                    or not any(directory.is_relative_to(base) for base in (self.root,self.data_dir))
                    or any(part.is_symlink() for part in (directory,*directory.parents))
                    or (directory.exists() and not directory.is_dir())):
                raise ValueError('native_business_directory_invalid')
        directory.mkdir(parents=True,exist_ok=True,mode=0o700)
        if directory.is_symlink():raise ValueError('native_business_directory_invalid')
        return directory

    def _catalog_context(self, manifest, *, staged=False):
        directory=self._business_directory(manifest.plugin_id)
        services=self._context_services
        project=getattr(self._activation,'services_for',None)
        if staged and project is not None:services=project(manifest.plugin_id,services)
        plugin_services,_=self._plugin_context_services(manifest,services)
        return HostContext(manifest.plugin_id,manifest.plugin_dir,directory,
            MappingProxyType({}),plugin_services,self.processes,manifest=manifest,
            credentials=self._credentials,workspace_dir=self.root,artifact_root=self.artifact_root)

    @staticmethod
    def _has_text_candidate(manifest):
        from .localization_resources import parse_localization
        hosting=manifest.metadata.get('hosting',{})
        declaration=parse_localization(manifest.metadata)
        return (manifest.interface_mode=='config_only' and not hosting.get('ui')
            and hosting.get('execution',{}).get('mode')!='process'
            and not is_nonexecuting_publication(manifest)
            and declaration is not None and declaration.schema_version==2)

    def _prepare_text_candidate(self,manifest,*,fixed=None):
        from .background_snapshot import freeze_localization_package
        from .development_sources import manifest_source_snapshot
        if not self._has_text_candidate(manifest):raise ValueError('localization_publication_invalid')
        owner_root=self.artifact_root/hashlib.sha256(manifest.plugin_id.encode()).hexdigest()/'localization'
        if not self.artifact_root.is_absolute():raise ValueError('localization_publication_invalid')
        for path in [self.artifact_root,owner_root.parent,owner_root]:
            if path.is_symlink():raise ValueError('localization_publication_invalid')
        source=manifest.plugin_dir
        if fixed is not None:
            digest=fixed.get('digest')
            if not isinstance(digest,str) or not re.fullmatch('[a-f0-9]{64}',digest):
                raise ValueError('localization_publication_invalid')
            source=owner_root/digest
            if Path(fixed.get('directory',''))!=source or source.is_symlink():
                raise ValueError('localization_publication_invalid')
            entries=list(source.rglob('*'))
            if any(p.is_symlink() for p in entries):raise ValueError('localization_publication_invalid')
            actual={p.relative_to(source).as_posix() for p in entries if not p.is_dir()}
            if actual!=set(fixed.get('files',{})):raise ValueError('localization_publication_invalid')
        result=freeze_localization_package(source,owner_root,manifest.metadata)
        if fixed is not None and result!=fixed:raise ValueError('localization_publication_invalid')
        return {'manifest':manifest,'fixed':result,'source':manifest_source_snapshot(manifest.metadata)}

    def _restore_text_candidates(self,journal,manifests):
        result={}
        records=journal.get('localization_packages',{})
        if type(records) is not dict:raise ValueError('localization_publication_invalid')
        for key,row in records.items():
            if type(row) is not dict or set(row)!={'fixed','source'}:
                raise ValueError('localization_publication_invalid')
            manifest=manifests.get(key)
            if manifest is None or not self._has_text_candidate(manifest):
                raise ValueError('localization_publication_invalid')
            current=self._prepare_text_candidate(manifest,fixed=row['fixed'])
            if current['source']!=row['source']:raise ValueError('localization_publication_invalid')
            result[key]=current
        return result

    def _committed_text_records(self):
        """Verify durable owner proof before preserving text; never consult workspace."""
        journal=self.sdk._baseline_home_receipt()['journal']
        memory=self.sdk._catalog_deployment
        if journal is None and memory is None:return {}
        if (journal!=memory or not isinstance(journal,dict) or journal.get('state')!='applied'
                or journal.get('catalog')!={'path':self._catalog_binding[0],'sha256':self.catalog_sha256}):
            raise ValueError('localization_publication_invalid')
        self._restore_text_candidates(journal,self._approved_manifests)
        return deepcopy(journal.get('localization_packages',{}))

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
            fixed,_,_=fixed_package(context,manifest=manifest,code_dir=Path(row['fixed']['directory']),ui_only=is_nonexecuting_publication(manifest))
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
                if any(is_nonexecuting_publication(selected.get(key)) for key in previous.get('packages',{})):
                    raise ValueError('ui_observation_required')
                NativeRuntime._restore_candidates(verifier,previous,selected)
                for key,row in previous.get('packages',{}).items():
                    actual=packages.get(key)
                    if actual is not None and (row['fixed']!=actual['fixed'] or row['source']!=actual['source']):
                        raise ValueError('loaded_baseline_journal_conflict')
            return normalized,packages
        home=sdk._baseline_home_receipt()
        if any(is_nonexecuting_publication(selected.get(key)) for key in (home['journal'] or {}).get('packages',{})):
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

    def _retirement_rows(self, snapshot, entry_id):
        rows=snapshot['nodes']
        target=next((row for row in rows if row['entry_id']==entry_id),None)
        key=target.get('registration_id') if target else None
        if (key not in self._approved_manifests or key in self._remote_ids or target.get('read_only_reason')
                or sum(row.get('registration_id')==key for row in rows)!=1):
            raise CordisControlError('entry_not_product_managed')
        provides=set((parse_interfaces(self._approved_manifests[key].metadata) or {}).get('provides',()))
        provides.add('product.python/'+key)
        blockers={}
        for name,manifest in self._approved_manifests.items():
            if name==key:continue
            optional=parse_optional_dependencies(manifest.metadata) or {}
            contract=parse_interfaces(manifest.metadata) or {}
            if (key in manifest.metadata['hosting'].get('dependencies',()) or key in optional.get('plugins',())
                    or provides.intersection(contract.get('consumes',())) or provides.intersection(optional.get('interfaces',()))):
                row=next((candidate for candidate in rows if candidate.get('registration_id')==name),{})
                blockers[row.get('entry_id',name)]=(name,row)
        for row in rows:
            if row['entry_id']!=entry_id and any(
                    dep.get('provider_entry_id')==entry_id for dep in row.get('dependencies',())):
                blockers[row['entry_id']]=(row.get('registration_id'),row)
        consumers=[dict(entry_id=identity,registration_id=name,state=(row.get('instance') or {}).get('state'),
                       label=self._approved_manifests[name].metadata.get('name') or self._approved_manifests[name].metadata.get('label') or name
                       if name in self._approved_manifests else row.get('label') or identity)
                   for identity,(name,row) in sorted(blockers.items())]
        return target,consumers

    def _preview_retirement(self, body, principal):
        owner=CordisGovernanceClient.owner_key(principal)
        with self._catalog_lock:
            snapshot=self._governance_request('governance.snapshot',{})
            revision=snapshot['config_revision']
            if revision!=body['expected_revision']:raise CordisControlError('configuration_revision_conflict')
            if self.phase!='running' or not self._catalog_binding:raise CordisControlError('trusted_catalog_binding_required')
            entry_id=body['entry_id']
            target,consumers=self._retirement_rows(snapshot,entry_id)
            inner=self._governance_request('governance.preview',{'owner_key':owner,'request':{
                'operation':'retire','entry_id':entry_id,'expected_revision':revision}})
            by_id={row['entry_id']:row for row in inner['affected_consumers']}
            by_id.update({row['entry_id']:row for row in consumers})
            blockers=list(inner['blocking_reasons'])
            if by_id and 'active_dependents' not in blockers:blockers.append('active_dependents')
            identity=str(uuid.uuid4())
            if not blockers:
                now=time.time()
                self._retirement_previews={k:v for k,v in self._retirement_previews.items() if v['expires']>now}
                if len(self._retirement_previews)>=16:raise CordisControlError('preview_blocked')
                from datetime import datetime
                self._retirement_previews[identity]=dict(owner=owner,entry_id=entry_id,key=target['registration_id'],
                    runtime=snapshot['runtime_id'],revision=revision,catalog_sha=self.catalog_sha256,
                    inner=inner['preview_id'],expires=datetime.fromisoformat(inner['expires_at']).timestamp())
            return {**inner,'preview_id':identity,'operation':'retire_and_withdraw','blocking_reasons':blockers,
                'affected_consumers':list(by_id.values()),
                'changes':[{'operation':'retire_and_withdraw','entry_id':entry_id,'parent_id':target.get('parent_id')}]}

    def _stage_retirement_catalog(self, key, expected_sha):
        path=Path(self._catalog_binding[0])
        raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=expected_sha:raise CordisControlError('catalog_revision_conflict')
        before=json.loads(raw)
        remaining=[row for row in before['plugins'] if row['plugin_id']!=key]
        if len(remaining)!=len(before['plugins'])-1 or not remaining:
            raise CordisControlError('approved_manifest_catalog_invalid')
        content=json.dumps({**before,'plugins':remaining},ensure_ascii=False,separators=(',',':')).encode()
        digest=hashlib.sha256(content).hexdigest()
        destination=path.with_name(digest+'.json')
        # The confirmed reduction is the only new operator artifact. Never replace
        # an existing digest-named file or derive data from workspace manifests.
        with tempfile.NamedTemporaryFile(dir=path.parent) as output:
            output.write(content);output.flush();os.fsync(output.fileno())
            try:os.link(output.name,destination)
            except FileExistsError:
                if destination.is_symlink() or destination.read_bytes()!=content:
                    raise CordisControlError('approved_manifest_catalog_invalid') from None
        return destination,digest

    def _apply_retirement(self, body, principal):
        owner=CordisGovernanceClient.owner_key(principal)
        with self._catalog_lock:
            plan=self._retirement_previews.get(body['preview_id'])
            if plan is None:return None  # Ordinary native operation owns this id.
            if plan['owner']!=owner or plan['expires']<=time.time():
                raise CordisControlError('preview_missing_or_expired')
            snapshot=self._governance_request('governance.snapshot',{})
            if self.catalog_sha256!=plan['catalog_sha'] or body['expected_revision']!=plan['revision'] or snapshot['config_revision']!=plan['revision']:
                raise CordisControlError('configuration_revision_conflict')
            if snapshot['runtime_id']!=plan['runtime']:raise CordisControlError('runtime_changed_since_preview')
            target,consumers=self._retirement_rows(snapshot,plan['entry_id'])
            if consumers:raise CordisControlError('active_dependents')
            expected=plan['catalog_sha']
            try:
                catalog=self._stage_retirement_catalog(plan['key'],expected)
                probe=self.preview_catalog(*catalog,principal,expected_catalog_sha256=expected,
                    _pending_retirement=plan['entry_id'])
                self._catalog_previews.pop(probe['preview_id'])
            except (ValueError,OSError) as error:
                code=str(error)
                raise CordisControlError(code if code in CORDIS_CONTROL_ERROR_STATUS else 'approved_manifest_catalog_invalid') from None
            self._retirement_previews.pop(body['preview_id'])
            retired_now=not target.get('retired')
            if retired_now:
                retired=self._governance_request('governance.apply',{'owner_key':owner,'request':{
                    'preview_id':plan['inner'],'expected_revision':plan['revision']}})
                if retired['application']!='applied':return retired
            try:
                preview=self.preview_catalog(*catalog,principal,expected_catalog_sha256=expected)
                result=self.apply_catalog(preview['preview_id'],principal,expected_revision=preview['config_revision'])
                if result['application']=='applied' and result['adopted'] and result['persisted']:
                    return {**result,'changed':True}
            except (ValueError,OSError):
                if self.phase!='running':raise CordisControlError('retirement_result_unknown') from None
            if self.phase!='running':raise CordisControlError('retirement_result_unknown')
            live=self._governance_request('governance.snapshot',{})
            return dict(application='failed',reason='retirement_withdrawal_incomplete',changed=retired_now,
                        config_revision=live['config_revision'],snapshot=live)

    @staticmethod
    def _market_restore_blob(directory, digest, content=None):
        """Publish immutable owner-only receipts, or verify one before reading."""
        if not isinstance(digest,str) or not re.fullmatch('[a-f0-9]{64}',digest):
            raise ValueError('reload_candidate_invalid')
        if any(p.is_symlink() for p in (directory,*directory.parents)):
            raise ValueError('reload_candidate_invalid')
        if content is not None:
            if hashlib.sha256(content).hexdigest()!=digest:
                raise ValueError('reload_candidate_invalid')
            directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        parent=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        name=digest+'.json'
        try:
            if content is not None:
                temporary=uuid.uuid4().hex+'.tmp'
                fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o400,dir_fd=parent)
                try:
                    with os.fdopen(fd,'wb') as stream:
                        stream.write(content);stream.flush();os.fsync(stream.fileno())
                    try:os.link(temporary,name,src_dir_fd=parent,dst_dir_fd=parent,follow_symlinks=False)
                    except FileExistsError:pass
                finally:
                    os.unlink(temporary,dir_fd=parent)
                os.fsync(parent)
            fd=os.open(name,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW,dir_fd=parent)
            with os.fdopen(fd,'rb') as stream:
                info=os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1
                        or info.st_uid!=os.geteuid() or info.st_mode&0o077 or info.st_size>16*1024*1024):
                    raise ValueError('reload_candidate_invalid')
                raw=stream.read(16*1024*1024+1)
            if hashlib.sha256(raw).hexdigest()!=digest:
                raise ValueError('reload_candidate_invalid')
            return raw
        finally:
            os.close(parent)

    def preview_market_transfer(self,plugin,artifact,principal,*,expected_catalog_sha256,expected_fixed=None,restore=None):
        """Installer-only entry after deployment pin and market package verification."""
        owner=CordisGovernanceClient.owner_key(principal)
        if not isinstance(artifact,str) or not re.fullmatch('[0-9a-f]{64}',artifact):
            raise ValueError('reload_candidate_invalid')
        with self._catalog_lock:
            if self.phase!='running' or not self._catalog_binding or self.catalog_sha256!=expected_catalog_sha256:
                raise ValueError('catalog_revision_conflict')
            prior=self._approved_manifests.get(plugin)
            if prior is None or prior.metadata.get('hosting',{}).get('execution',{}).get('mode')!='process':
                raise ValueError('approved_manifest_identity_required')
            from .manifest_catalog import read_manifest_catalog
            def load_catalog(path,digest):
                parsed=read_manifest_catalog(path,digest,plugin_root=self.root/'plugins',managed_root=self.market_import_root)
                raw=Path(path).read_bytes()
                if hashlib.sha256(raw).hexdigest()!=digest:
                    raise ValueError('catalog_revision_conflict')
                entries=json.loads(raw)
                return parsed,entries,next(row for row in entries['plugins'] if row['plugin_id']==plugin)
            _,current,entry=load_catalog(*self._catalog_binding)
            archive=self.market_catalog_root.parent/'transfer-receipts'
            imported=self.market_import_root/(plugin+'-'+artifact)
            if restore is None:
                if prior.plugin_dir.parent!=self.root/'plugins':
                    raise ValueError('approved_manifest_identity_required')
                original=self._catalog_fixed_input(plugin)
                if original['fixed']['digest']!=expected_fixed:
                    raise ValueError('reload_candidate_changed')
                target=self._write_market_catalog(plugin,artifact,expected_catalog_sha256,builtin=prior)
                path=self.market_catalog_root/(target+'.json')
                selected,_,market_entry=load_catalog(path,target)
                new=selected[plugin]
                if {k:v for k,v in new.metadata.items() if k!='version'}!={k:v for k,v in prior.metadata.items() if k!='version'}:
                    raise ValueError('approved_manifest_identity_required')
                fixed,_,_=fixed_package(self._catalog_context(new),manifest=new)
                proof={'entry':entry,'market_entry':market_entry,'market_fixed':fixed['digest'],'plugin':plugin,'artifact':artifact,'owner':owner,'to':target,
                    'before':dict(zip(('path','sha256'),self._catalog_binding)),
                    'package':{'fixed':original['fixed'],'source':original['source'],
                        'receipt':{'package_digest':expected_fixed}}}
                raw=json.dumps(proof,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
                restore=hashlib.sha256(raw).hexdigest()
                self._market_restore_blob(archive,restore,raw)
                reversing=False
            else:
                proof=json.loads(self._market_restore_blob(archive,restore))
                if (prior.plugin_dir!=imported or proof['plugin']!=plugin or proof['artifact']!=artifact
                        or proof['owner']!=owner or entry!=proof['market_entry']):
                    raise ValueError('approved_manifest_identity_required')
                current_fixed=self._catalog_fixed_input(plugin)
                if current_fixed['fixed']['digest']!=proof['market_fixed']:
                    raise ValueError('reload_candidate_changed')
                if proof['to']==self.catalog_sha256:
                    path=Path(proof['before']['path']);target=proof['before']['sha256']
                else:
                    current['plugins']=[proof['entry'] if row['plugin_id']==plugin else row for row in current['plugins']]
                    content=(json.dumps(current,ensure_ascii=False,sort_keys=True,separators=(',',':'))+'\n').encode()
                    target=hashlib.sha256(content).hexdigest()
                    self._market_restore_blob(self.market_catalog_root,target,content)
                    path=self.market_catalog_root/(target+'.json')
                reversing=True
            transfer={'key':restore,'plugin':plugin,'reverse':reversing}
            plan=self.preview_catalog(path,target,principal,expected_catalog_sha256=expected_catalog_sha256,
                existing_package_source='changed_workspace',_transfer=transfer)
            self.governance._audit(principal,{'operation':'reload','entry_id':'catalog:'+target,
                'preview_id':plan['preview_id'],'revision':plan['config_revision'],'targets':plan['affected'],
                'outcome':'preview','reason':''})
            return {**plan,'restore_key':restore}

    def _market_transfer_candidate(self,transfer,manifest,binding,old,generation):
        key=transfer['plugin']
        archive=self.market_catalog_root.parent/'transfer-receipts'
        proof=json.loads(self._market_restore_blob(archive,transfer['key']))
        if proof['owner']!=binding['owner'] or proof['plugin']!=key:
            raise ValueError('approved_manifest_identity_required')
        if not transfer['reverse']:
            current=self._catalog_fixed_input(key)
            if current['fixed']!=proof['package']['fixed'] or current['source']!=proof['package']['source']:
                raise ValueError('reload_candidate_changed')
            candidate=prepare_fixed_catalog(self._catalog_context(manifest),manifest,binding,old,generation)
            if candidate['fixed']['digest']!=proof['market_fixed']:
                raise ValueError('reload_candidate_changed')
            return candidate
        if self._catalog_fixed_input(key)['fixed']['digest']!=proof['market_fixed']:
            raise ValueError('reload_candidate_changed')
        candidate=self._restore_candidates({'packages':{key:proof['package']}},{key:manifest})[key]
        source=candidate['source']['manifest_sha256']
        receipt={'version':candidate['manifest'].version,'manifest_sha256':source,
            'target_manifest_sha256':source,'old_manifest_sha256':old['manifest_sha256'],
            'package_digest':candidate['fixed']['digest'],'old_instance_id':generation}
        receipt['fingerprint']=hashlib.sha256(json.dumps({'binding':binding,'receipt':receipt},
            sort_keys=True,separators=(',',':')).encode()).hexdigest()
        return {**candidate,'binding':dict(binding),'receipt':receipt}

    def write_market_catalog(self, plugin_id, artifact_sha, expected_catalog_sha256, *, replace_artifact=None):
        """Bind one imported package to the exact current catalog and previous managed artifact."""
        return self._write_market_catalog(plugin_id,artifact_sha,expected_catalog_sha256,replace_artifact=replace_artifact)

    def _write_market_catalog(self,plugin_id,artifact_sha,expected_catalog_sha256,*,replace_artifact=None,builtin=None):
        from .manifest_catalog import read_manifest_catalog
        with self._catalog_lock:
            if self.phase!='running' or self._catalog_binding is None:
                raise ValueError('trusted_catalog_binding_required')
            if expected_catalog_sha256!=self.catalog_sha256:
                raise ValueError('catalog_revision_conflict')
            prior = self._approved_manifests.get(plugin_id)
            if builtin is not None:
                if prior is not builtin or prior.plugin_dir.parent!=self.root/'plugins':
                    raise ValueError('approved_manifest_identity_required')
            elif prior:
                if replace_artifact is None or prior.plugin_dir != self.market_import_root / (plugin_id + '-' + replace_artifact):
                    raise ValueError('market_plugin_exists')
            elif replace_artifact is not None:
                raise ValueError('catalog_revision_conflict')
            current, digest=self._catalog_binding
            catalog=read_manifest_catalog(current,digest,plugin_root=self.root/'plugins',
                                          managed_root=self.market_import_root)
            source=Path(current).read_bytes()
            if hashlib.sha256(source).hexdigest()!=digest or set(catalog)!=set(self._approved_manifests):
                raise ValueError('approved_manifest_catalog_invalid')
            directory=self.market_import_root/(plugin_id+'-'+artifact_sha)
            manifest=directory/'plugin.json'
            if any(part.is_symlink() for part in (manifest,*manifest.parents)):
                raise ValueError('approved_manifest_catalog_invalid')
            raw=manifest.read_bytes()
            data=json.loads(source)
            if prior is not None:
                data['plugins'] = [item for item in data['plugins'] if item['plugin_id'] != plugin_id]
            data['plugins'].append({'plugin_dir':str(directory),'plugin_id':plugin_id,
                'manifest_sha256':hashlib.sha256(raw).hexdigest(),
                'manifest_base64':base64.b64encode(raw).decode('ascii')})
            content=(json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'))+'\n').encode()
            target=hashlib.sha256(content).hexdigest()
            if any(part.is_symlink() for part in (self.market_catalog_root,*self.market_catalog_root.parents)):
                raise ValueError('approved_manifest_catalog_invalid')
            self.market_catalog_root.mkdir(parents=True,exist_ok=True,mode=0o700)
            path=self.market_catalog_root/(target+'.json')
            if path.is_symlink():
                raise ValueError('approved_manifest_catalog_invalid')
            if path.exists():
                if path.read_bytes()!=content:
                    raise ValueError('approved_manifest_catalog_invalid')
            else:
                with tempfile.NamedTemporaryFile(dir=self.market_catalog_root,delete=False) as stream:
                    temporary=Path(stream.name)
                    try:
                        stream.write(content);stream.flush();os.fsync(stream.fileno())
                        temporary.chmod(0o400);os.replace(temporary,path)
                    finally:
                        temporary.unlink(missing_ok=True)
            return target

    def _market_install_baseline(self, after, changed, snapshot, affected, *, transfer=False):
        """Carry verified live baseline bytes into the first imported catalog's journal."""
        source=getattr(self,'market_import_root',None)
        if source is None or not transfer and not any(key in after and key not in self._approved_manifests
                                     and after[key].plugin_dir.parent==source for key in changed):
            return {}
        return self._capture_active_fixed_inputs(after,snapshot,affected)

    def _capture_active_fixed_inputs(self, after, snapshot, affected):
        known=(self.sdk._catalog_deployment or {}).get('packages',{})
        carry={}
        for node in snapshot['nodes']:
            key=node.get('registration_id')
            manifest=self._approved_manifests.get(key)
            if (manifest is None or key in known or key in affected or key not in after
                    or manifest.metadata.get('hosting',{}).get('execution',{}).get('mode')!='process'
                    or (node.get('instance') or {}).get('state')!='ACTIVE'):
                continue
            live=self._catalog_fixed_input(key)
            carry[key]={'fixed':live['fixed'],'source':live['source'],
                        'receipt':{'package_digest':live['fixed']['digest']}}
        return carry

    def preview_catalog_digest(self,body,principal):
        """Existing authenticated control door selects only a digest-named artifact.

        The operator stages <sha256>.json beside the already bound catalog.
        Requests never select a filesystem path, root, service or module.
        """
        CordisGovernanceClient.owner_key(principal)
        if self._catalog_binding is None:raise ValueError('trusted_catalog_binding_required')
        required={'expected_catalog_sha256','target_catalog_sha256'}
        if (not isinstance(body,dict) or not required<=set(body) or set(body)-required-{'existing_package_source','ui_updates'}
                or body.get('existing_package_source') not in (None,'current_fixed','changed_workspace','current_fixed_ui')):
            raise ValueError('approved_manifest_catalog_invalid')
        for value in (body[key] for key in required):
            if not isinstance(value,str) or len(value)!=64 or any(c not in '0123456789abcdef' for c in value):
                raise ValueError('approved_manifest_catalog_invalid')
        filename=body['target_catalog_sha256']+'.json'
        folders=[Path(self._catalog_binding[0]).parent]
        for folder in (getattr(self,'_initial_catalog_dir',None),getattr(self,'market_catalog_root',None)):
            if folder is not None and folder not in folders:folders.append(folder)
        path=next((p/filename for p in folders if (p/filename).exists()),folders[0]/filename)
        return self.preview_catalog(path,body['target_catalog_sha256'],principal,
            expected_catalog_sha256=body['expected_catalog_sha256'],
            existing_package_source=body.get('existing_package_source'),ui_updates=body.get('ui_updates'))

    def preview_catalog(self,catalog_path,catalog_sha256,principal,*,expected_catalog_sha256,existing_package_source=None,ui_updates=None,_pending_retirement=None,_transfer=None):
        from .manifest_catalog import read_manifest_catalog
        owner=CordisGovernanceClient.owner_key(principal)
        if existing_package_source not in (None,'current_fixed','changed_workspace','current_fixed_ui'):raise ValueError('approved_manifest_catalog_invalid')
        if existing_package_source == 'current_fixed_ui':
            from .ui_package_delta import validate_ui_updates
            validate_ui_updates(ui_updates)
        elif ui_updates is not None:
            raise ValueError('ui_delta_invalid')
        with self._catalog_lock:
            if self.phase!='running' or self._catalog_binding is None:
                raise ValueError('trusted_catalog_binding_required')
            if expected_catalog_sha256!=self.catalog_sha256:raise ValueError('catalog_revision_conflict')
            if Path(catalog_path).parent not in {Path(self._catalog_binding[0]).parent,
                    getattr(self,'_initial_catalog_dir',None),getattr(self,'market_catalog_root',None)}:
                raise ValueError('approved_manifest_catalog_invalid')
            after=read_manifest_catalog(catalog_path,catalog_sha256,plugin_root=self.root/'plugins',
                                        managed_root=getattr(self,'market_import_root',None))
            before=self._approved_manifests
            withdrawn=set(before)-set(after)
            archived=set((self.sdk._catalog_deployment or {}).get('withdrawn', ()))
            if archived.intersection(after):
                raise ValueError('catalog_withdrawal_requires_explicit_retirement')
            moved = [k for k in before.keys() & after.keys() if after[k].plugin_dir != before[k].plugin_dir]
            if _transfer is not None:
                key=_transfer['plugin']
                def declaration(m):
                    return {k:v for k,v in m.metadata.items() if k!='version'}
                if (moved!=[key] or set(before)!=set(after) or declaration(before[key])!=declaration(after[key])
                        or any(before[k].metadata!=after[k].metadata for k in before if k!=key)
                        or {before[key].plugin_dir.parent,after[key].plugin_dir.parent}!=
                           {self.root/'plugins',self.market_import_root}):
                    raise ValueError('approved_manifest_identity_required')
            elif moved and not (len(moved) == 1 and existing_package_source == 'changed_workspace'
                    and Path(catalog_path).parent == self.market_catalog_root
                    and before[moved[0]].plugin_dir.parent == after[moved[0]].plugin_dir.parent == self.market_import_root
                    and set(before) == set(after)
                    and all(before[k].metadata == after[k].metadata for k in before if k != moved[0])):
                raise ValueError('approved_manifest_identity_required')
            changed=[key for key,value in after.items() if key not in before or value.metadata!=before[key].metadata]
            if _transfer is not None:changed=[_transfer['plugin']]
            if withdrawn:
                if changed or withdrawn & set(self._remote_ids):
                    raise ValueError('catalog_withdrawal_requires_explicit_retirement')
                for m in after.values():
                    optional=parse_optional_dependencies(m.metadata)
                    if withdrawn.intersection(m.metadata['hosting'].get('dependencies', ())) or (
                        optional and withdrawn.intersection(optional.get('plugins', ()))):
                        raise ValueError('active_dependents')
                changed=sorted(withdrawn)
            if existing_package_source == 'current_fixed_ui':
                if (catalog_sha256 != expected_catalog_sha256 or set(after) != set(before)
                        or changed or not set(ui_updates) <= set(before)):
                    raise ValueError('ui_delta_invalid')
                changed = list(ui_updates)
            if not changed:raise ValueError('catalog_unchanged')
            if set(changed)&set(self._remote_ids):raise ValueError('native_registration_not_deployed')
            interfaces={name for m in after.values() for name in (parse_interfaces(m.metadata) or {}).get('provides',())}
            registry=catalog_for(self.host.services)
            for m in after.values():registry.validate(m.metadata,interfaces,mode=m.metadata.get('hosting',{}).get('execution',{}).get('mode','in_process'))
            validate_dependency_cycles(after)
            validate_projection_providers(after)
            snapshot=self._governance_request('governance.snapshot',{})
            if withdrawn:
                rows=[n for n in snapshot['nodes'] if n.get('registration_id') in withdrawn]
                if (len(rows)!=len(withdrawn) or {n['registration_id'] for n in rows}!=withdrawn
                        or any(not (_pending_retirement==n['entry_id'] and len(withdrawn)==1) and
                               (n.get('retired') is not True or n.get('desired_enabled') or n.get('effective_enabled')
                                or n.get('execution_instance_id') is not None) for n in rows)):
                    raise ValueError('catalog_withdrawal_requires_explicit_retirement')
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
            if [row['id'] for row in new_entries if row['id'] in old_by_id]!=[k for k in old_by_id if k not in withdrawn]:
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
            if _transfer is not None and (_transfer['plugin'] not in affected
                                          or set(affected)-set(before)):
                raise ValueError('approved_manifest_identity_required')
            if withdrawn and set(affected)!=withdrawn:raise ValueError('active_dependents')
            for key in affected:
                current=self.executor.source_snapshot(key)['instance_id'] if key in self.executor._registrations else None
                if current!=generations[key]:raise ValueError('runtime_changed_since_preview')
            request.update(affected=affected,generations=generations)
            manifest_affected=[key for key in affected if key in after]
            retained={}
            if existing_package_source in ('current_fixed','changed_workspace','current_fixed_ui'):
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
                if (existing_package_source in ('current_fixed','current_fixed_ui')
                    or existing_package_source=='changed_workspace' and key not in changed)
                and key in before and (after[key].interface_mode!='config_only' or is_nonexecuting_publication(after[key]))}
            if existing_package_source is not None:
                binding['existing_package_source']=existing_package_source
                if ui_updates is not None:binding['ui_updates']=deepcopy(ui_updates)
                binding['fixed_sources']={key:{'package_digest':value['fixed']['digest'],
                    'manifest_sha256':value['source']['manifest_sha256']} for key,value in fixed_inputs.items()}
            candidates={}
            prior_text=self._committed_text_records()
            text_records={key:row for key,row in prior_text.items()
                if key in after and self._has_text_candidate(after[key])}
            text_candidates={}
            for key in changed:
                m=after[key]
                if key in self._remote_ids or not self._has_text_candidate(m):continue
                if existing_package_source in ('current_fixed','current_fixed_ui'):
                    raise ValueError('localization_current_fixed_update_unsupported')
                candidate=self._prepare_text_candidate(m)
                text_candidates[key]=candidate
                text_records[key]={k:v for k,v in candidate.items() if k!='manifest'}
            for key in manifest_affected:
                m=after[key]
                if m.interface_mode=='config_only' and not is_nonexecuting_publication(m):continue
                old=self.executor.source_snapshot(key)['registered'] if key in self.executor._registrations else None
                if _transfer is not None and key==_transfer['plugin']:
                    candidates[key]=self._market_transfer_candidate(_transfer,m,binding,old,generations[key])
                elif _transfer is not None:
                    # Only the source being transferred may read new bytes.
                    candidates[key]=prepare_current_fixed_reload(self._catalog_context(m),
                        fixed_inputs[key],binding,old,generations[key],ui_only=is_nonexecuting_publication(m))
                elif existing_package_source == 'current_fixed_ui':
                    from .ui_package_delta import prepare_fixed_ui_catalog
                    candidates[key]=prepare_fixed_ui_catalog(self._catalog_context(m),m,binding,old,generations[key],
                        existing_package=fixed_inputs.get(key),ui_update=ui_updates.get(key))
                else:
                    candidates[key]=prepare_fixed_catalog(self._catalog_context(m),m,binding,old,generations[key],existing_package=fixed_inputs.get(key),ui_only=is_nonexecuting_publication(m))
            self._catalog_previews={key:value for key,value in self._catalog_previews.items() if value['binding']['expires']>time.time()*1000}
            if len(self._catalog_previews)>=16:raise ValueError('catalog_preview_capacity')
            self._catalog_previews[identity]={'binding':binding,'manifests':after,'candidates':candidates,
                'request':request,'catalog':{'path':str(Path(catalog_path)),'sha256':catalog_sha256},
                'market_transfer':_transfer,'market_baseline':self._market_install_baseline(after,changed,snapshot,affected,transfer=_transfer is not None),
                'fixed_inputs':fixed_inputs,'manifest_affected':manifest_affected,'retained_disabled_unfixed':retained,
                'text_candidates':text_candidates,'text_records':text_records,'prior_text':prior_text}
            return {'preview_id':identity,'config_revision':snapshot['config_revision'],'runtime_id':snapshot['runtime_id'],
                'affected':affected,'changed':changed,'old_catalog_sha256':self.catalog_sha256,
                'new_catalog_sha256':catalog_sha256,'expires':binding['expires'],
                'staged_manifest_ids':list(manifest_affected),'retained_disabled_unfixed_ids':list(retained)}

    def apply_catalog(self,preview_id,principal,*,expected_revision):
        try:preview_id=uuid.UUID(str(preview_id)).hex
        except (ValueError,TypeError,AttributeError):raise ValueError('preview_missing_or_expired') from None
        from .manifest_catalog import read_manifest_catalog
        owner=CordisGovernanceClient.owner_key(principal)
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
            verified=read_manifest_catalog(plan['catalog']['path'],plan['catalog']['sha256'],plugin_root=self.root/'plugins',
                                           managed_root=getattr(self,'market_import_root',None))
            baseline=self._market_install_baseline(after,request['changed'],snapshot,request['affected'],transfer=plan.get('market_transfer') is not None)
            if baseline!=plan.get('market_baseline',{}):
                raise ValueError('reload_candidate_changed')
            if any(verified[k].metadata!=after[k].metadata for k in after):raise ValueError('reload_candidate_invalid')
            if self._committed_text_records()!=plan['prior_text']:
                raise ValueError('localization_publication_invalid')
            for key,candidate in plan['text_candidates'].items():
                current=self._prepare_text_candidate(after[key])
                if current['fixed']!=candidate['fixed'] or current['source']!=candidate['source']:
                    raise ValueError('localization_publication_invalid')
            for key,candidate in plan['candidates'].items():
                original=plan.get('fixed_inputs',{}).get(key)
                current_input=self._catalog_fixed_input(key) if original is not None else None
                if original is not None and (current_input['fixed']!=original['fixed'] or current_input['source']!=original['source']):
                    raise ValueError('reload_candidate_invalid')
                old_source=self.executor.source_snapshot(key)['registered'] if key in self.executor._registrations else None
                transfer=plan.get('market_transfer')
                if transfer is not None and key==transfer['plugin']:
                    current=self._market_transfer_candidate(transfer,after[key],binding,old_source,request['generations'][key])
                elif transfer is not None:
                    current=prepare_current_fixed_reload(self._catalog_context(after[key]),
                        current_input,binding,old_source,request['generations'][key],ui_only=is_nonexecuting_publication(after[key]))
                elif binding.get('existing_package_source') == 'current_fixed_ui':
                    from .ui_package_delta import prepare_fixed_ui_catalog
                    current=prepare_fixed_ui_catalog(self._catalog_context(after[key]),after[key],binding,
                        old_source,request['generations'][key],existing_package=current_input,
                        ui_update=binding['ui_updates'].get(key))
                else:
                    current=prepare_fixed_catalog(self._catalog_context(after[key]),after[key],binding,
                        old_source,request['generations'][key],existing_package=current_input,ui_only=is_nonexecuting_publication(after[key]))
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
                if plan.get('market_transfer') and plan['market_transfer']['reverse']:
                    # A hot replacement expects the fixed manifest. Startup instead
                    # compares its registration to the catalog version and rebinds
                    # old_manifest_sha256 after authenticating the pinned bytes.
                    receipt=packages[plan['market_transfer']['plugin']]['receipt']
                    receipt.pop('target_manifest_sha256')
                prior=self.sdk._catalog_deployment or {}
                withdrawn=self._approved_manifests.keys()-after.keys()
                packages={**baseline,**{k:v for k,v in prior.get('packages',{}).items() if k in after},**packages}
                journal={'state':'pending','catalog':plan['catalog'],'previous_catalog':{'path':self._catalog_binding[0],'sha256':self.catalog_sha256},
                    'request':deepcopy(request),'packages':packages}
                if withdrawn or prior.get('withdrawn'):
                    journal['withdrawn']=sorted((set(prior.get('withdrawn',())) | withdrawn) - after.keys())
                journal['localization_packages']=deepcopy(plan['text_records'])
                try:result=self.sdk.deploy_catalog(request,journal)
                except BaseException:
                    if getattr(self.sdk,'_catalog_dispatch_started',False):
                        uncertain=True;self.phase='catalog_result_unknown'
                    raise
                if result.get('adopted') is True and result.get('persisted') is True:
                    for key in withdrawn:self._approved_manifests.pop(key)
                    self._approved_manifests.update(after)
                    self._catalog_binding=(plan['catalog']['path'],plan['catalog']['sha256'])
                    self._virgin_catalog_home=False
                    committed=True
                elif getattr(self.sdk,'_catalog_dispatch_started',False):
                    uncertain=True;self.phase='catalog_recovery_required'
                return result
            finally:
                if not uncertain:
                    self.executor.finish_catalog(request['affected'],committed=committed,
                                                 withdrawn=withdrawn if committed else ())
                    if finish is not None:finish(committed=committed)
                    if committed:
                        self.executor.publish_localization_candidates({**plan['candidates'],**plan['text_candidates']})
                        self.executor.revoke_localization_publications([key for key,m in after.items()
                            if 'localization' not in m.metadata.get('hosting',{})])
                        published=self._deployment_options.get('_catalog_published')
                        if callable(published):published(self.host.manifests)

    def _withdraw_governance_submission(self,body,principal):
        """Close tracking after a proven control generation boundary; never replay."""
        CordisGovernanceClient.owner_key(principal)
        audit=self._governance_audit
        if not callable(getattr(audit,'read_submission',None)) or not callable(getattr(audit,'withdraw_submission',None)):
            raise CordisControlError('submission_unresolved')
        with self._catalog_lock:
            try:original=audit.read_submission(principal,body)
            except ValueError as error:
                code=str(error) if str(error) in {'submission_not_found','submission_mismatch'} else 'governance_audit_unavailable'
                raise CordisControlError(code) from None
            if original['status'] in {'applied','withdrawn'}:return original
            try:
                created=datetime.fromisoformat(original['created_at'])
                started=self._submission_started_at
                if (created.tzinfo is None or not isinstance(started,(int,float))
                        or not created.timestamp()<started<=time.time() or created.timestamp()+60>=time.time()
                        or self.phase!='running'):
                    raise CordisControlError('submission_unresolved')
                snapshot=self._governance_request('governance.snapshot',{})
                if (snapshot.get('observation',{}).get('status')!='fresh'
                        or snapshot.get('runtime_id')!=self._submission_ready_runtime
                        or snapshot.get('runtime_id')!=body['runtime_id']
                        or snapshot.get('config_revision')!=body['expected_revision']):
                    raise CordisControlError('submission_mismatch')
                activity=self.executor.activity()
                if not isinstance(activity,dict) or any(not isinstance(row,dict) or any(
                        type(row.get(key)) is not int or row[key]!=0
                        for key in ('in_flight','pending_transport','pending_providers')) for row in activity.values()):
                    raise CordisControlError('submission_unresolved')
                # No RPC under the SDK owner mutex. Verify its durable home and
                # pending deployment before recording an independent audit event.
                with self.sdk._owner_mutex():
                    if self.sdk._pending or self.sdk._expired_reload_applies:
                        raise CordisControlError('submission_unresolved')
                    journal=self.sdk._baseline_home_receipt()['journal']
                    if not self._catalog_binding or journal!=self.sdk._catalog_deployment:
                        raise CordisControlError('submission_unresolved')
                    catalog={'path':self._catalog_binding[0],'sha256':self._catalog_binding[1]}
                    if journal is None:
                        if not getattr(self,'_virgin_catalog_home',False):raise CordisControlError('submission_unresolved')
                    elif journal.get('state')!='applied' or journal.get('catalog')!=catalog:
                        raise CordisControlError('submission_unresolved')
                    proof={'runtime_id':snapshot['runtime_id'],'config_revision':snapshot['config_revision'],
                           'catalog_sha256':catalog['sha256']}
                # The governance lock still fences every public apply. Do not
                # hold the SDK's RPC receive mutex during bounded audit IO.
                return audit.withdraw_submission(principal,body,proof)
            except CordisControlError:raise
            except Exception:raise CordisControlError('submission_unresolved') from None

    def _governance_request(self,method,params):
        # Serialize approved catalog publication with a successful ordinary reload's
        # durable code receipt. Preview/failed/unknown applications never advance it.
        applying = method in {'governance.apply', 'governance/apply'}
        with self._catalog_lock if applying else nullcontext():
            kwargs = {}
            if applying and self._deployment_options.get('_bootstrap_approved_catalog') is True:
                # Required workers may restart in sequence. Extend only a valid
                # reload preview; ordinary fixed-container operations keep 90 s.
                reload_preview = (self.sdk._reload_preview_for_apply('governance/apply', params)
                                  if isinstance(params, dict) else None)
                kwargs['timeout_s'] = 120 if reload_preview is not None else 90
            with self.executor._condition:observed_publications=dict(self.executor._localization_publications)
            result=self.sdk.request(method,params,**kwargs)
            if (applying and self._catalog_binding
                    and isinstance(result,dict) and result.get('application')=='applied'):
                preview_id=params.get('request',{}).get('preview_id')
                packages={}
                publication_candidates={}
                with self.executor._condition:
                    for key,instance in self.executor._instances.items():
                        service=instance.service
                        ui_only=is_nonexecuting_publication(self._approved_manifests.get(key))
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
                        publication_candidates[key]=candidate
                if packages:
                    self.sdk.persist_reload_packages({'path':self._catalog_binding[0],'sha256':self._catalog_binding[1]},packages)
                    self.executor.publish_localization_candidates(publication_candidates)
                    self._virgin_catalog_home=False
            snapshots=[result] if isinstance(result,dict) and isinstance(result.get('nodes'),list) else []
            if isinstance(result,dict) and isinstance(result.get('snapshot'),dict):snapshots.append(result['snapshot'])
            for snapshot in snapshots:
                bound=list(observed_publications)
                unavailable=[]
                for key in bound:
                    rows=[node for node in snapshot['nodes'] if node.get('registration_id')==key]
                    if len(rows)!=1 or rows[0].get('retired') is True:unavailable.append(key)
                self.executor.revoke_localization_publications(unavailable,expected=observed_publications)
                # Only a successful trusted control receipt may restore a retired
                # fixed proof. HTTP reads never consult the durable supplier.
                if applying and result.get('application')=='applied' and self._catalog_binding:
                    for node in snapshot['nodes']:
                        key=node.get('registration_id')
                        if (key not in self._approved_manifests or node.get('retired') is True
                                or self.executor._localization_publication(key) is not None):continue
                        if sum(row.get('registration_id')==key for row in snapshot['nodes'])!=1:continue
                        if 'localization' not in self._approved_manifests[key].metadata.get('hosting',{}):continue
                        try:
                            with self.executor._condition:registration=self.executor._registrations.get(key)
                            proof=self._committed_start_candidate(key)
                            if proof is None:continue
                            actual=self._catalog_fixed_input(key)
                            if actual['fixed']!=proof['fixed'] or actual['source']!=proof['source']:continue
                        except (ValueError,HostError):continue
                        self.executor.publish_localization_candidates({key:proof},expected_registrations={key:registration})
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
        if is_nonexecuting_publication(manifest):registration=replace(registration,reload_context=context)
        if (self._catalog_binding is not None
                and (manifest.metadata.get('hosting',{}).get('execution',{}).get('mode')=='process' or is_nonexecuting_publication(manifest))):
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
        self._submission_started_at=time.time()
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
            self.phase='running'
            if self._catalog_binding:
                journal=self.sdk._baseline_home_receipt()['journal']
                if journal!=self.sdk._catalog_deployment or (journal is not None and
                        (journal.get('state')!='applied' or journal.get('catalog')!=
                        {'path':self._catalog_binding[0],'sha256':self.catalog_sha256})):
                    raise ValueError('localization_publication_invalid')
                if journal is None and self._virgin_catalog_home:
                    # Record the verified live bytes on the initial start. A restart
                    # must validate these same packages instead of rereading mutable source.
                    snapshot_packages = self._capture_active_fixed_inputs(
                        self._approved_manifests, snapshot, set())
                    wanted = {key for key, manifest in self._approved_manifests.items()
                              if manifest.metadata['hosting'].get('default_enabled') is True
                              and manifest.metadata['hosting'].get('execution', {}).get('mode') == 'process'}
                    if set(snapshot_packages) != wanted:
                        raise ValueError('community_initial_plugin_registration_incomplete')
                    self.sdk.persist_reload_packages(
                        {'path': self._catalog_binding[0], 'sha256': self.catalog_sha256},
                        snapshot_packages)
                    journal = self.sdk._baseline_home_receipt()['journal']
                    self.executor.publish_localization_candidates(
                        self._restore_candidates(journal, self._approved_manifests))
                    self._virgin_catalog_home = False
                if journal is not None:
                    self.executor.publish_localization_candidates(
                        self._restore_text_candidates(journal,self._approved_manifests))
                published=self._deployment_options.get('_catalog_published')
                if callable(published):published(self.host.manifests)
            self._submission_ready_runtime=snapshot['runtime_id']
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
