"""Only shipped modules in this platform package are trusted provider registrations.

Manifest/configuration/request data never selects import names. Adding a provider
uses its own DESCRIPTORS/create module, without editing central plugin conditionals.
"""
from importlib import import_module
from pkgutil import iter_modules
from dsh_plugin_runtime.public_services import ServiceCatalog, ServiceContractError, ManifestServices, ServiceProvider, validate_directory_contract


def assemble(options):
    modules = [import_module(f"{__name__}.{name}") for _, name, _ in sorted(iter_modules(__path__), key=lambda item: item.name) if not name.startswith("_") and name != "development_sources"]
    options=dict(options)
    from .record import _approved_manifests,_state,activation_preflight
    _approved_manifests(options.get("approved_manifests"))
    state=_state(options)
    catalog = ServiceCatalog()
    owners=set()
    for module in modules:
        declarations=[hasattr(module,key) for key in ('RULE_MANIFEST_OWNER','RULE_DESCRIPTORS','bind_rules')]
        if any(declarations) and not all(declarations):raise ServiceContractError('invalid_rule_service_declaration')
        for field in ('RULE_MANIFEST_OWNER','MANIFEST_OWNER','CORDIS_OWNER'):
            if not hasattr(module,field):continue
            owner=getattr(module,field)
            if owner in owners:raise ServiceContractError('duplicate_service_owner')
            owners.add(owner)
        if all(declarations):
            ManifestServices(module.RULE_MANIFEST_OWNER,tuple(module.RULE_DESCRIPTORS),module.bind_rules)
        for descriptor in (*getattr(module, "DESCRIPTORS", ()),*getattr(module,'RULE_DESCRIPTORS',())):
            catalog.register(descriptor)
    # Validate all registrations before constructing any stores/services.
    directory = next((module for module in modules if module.__name__ == f'{__name__}.directory'), None)
    if directory is not None:
        own_catalog = ServiceCatalog()
        for descriptor in getattr(directory, 'DESCRIPTORS', ()):
            own_catalog.register(descriptor)
        method = getattr(getattr(directory, 'DirectoryService', None), 'validate_user', None)
        validate_directory_contract(own_catalog, method)
        validate_directory_contract(catalog, method)
    from . import record, config_supply
    services = {}
    manifest_services=[]
    cordis_providers=[]
    eager=[]
    for module in modules:
        if hasattr(module,'RULE_MANIFEST_OWNER'):
            manifest_services.append(ManifestServices(module.RULE_MANIFEST_OWNER,tuple(module.RULE_DESCRIPTORS),module.bind_rules))
        if not hasattr(module, "DESCRIPTORS"):
            continue
        if hasattr(module,'MANIFEST_OWNER'):
            manifest_services.append(ManifestServices(module.MANIFEST_OWNER,tuple(module.DESCRIPTORS),module.bind))
            continue
        if hasattr(module,'CORDIS_OWNER'):
            # Only a shipped trusted module can supply this callable; neither
            # manifests nor request/config data select a Python import/factory.
            cordis_providers.append(ServiceProvider(module.CORDIS_OWNER,tuple(module.DESCRIPTORS),
                lambda managed,module=module:module.create({**options,'services':managed,'_deployment_options':options}),
                tuple(getattr(module,'DEPENDENCIES',()))))
            if module in (record,config_supply):eager.append(module)
            continue
        eager.append(module)
    for module in eager:
        if module in (record,config_supply):
            module.prepare(options)
            continue
        values = module.create(options)
        if not isinstance(values, dict) or set(values) & set(services):
            raise ServiceContractError("invalid_or_duplicate_service_factory")
        allowed = {item.key for item in module.DESCRIPTORS}
        if set(values) - allowed:
            raise ServiceContractError("undeclared_factory_service")
        services.update(values)
    services["_public_services"] = catalog
    services["_cordis_manifest_services"]=tuple(manifest_services)
    services["_cordis_providers"]=tuple(cordis_providers)
    services["_deployment_state"]=state
    services["_activation_preflight"]=activation_preflight(options,services)
    services["_deployment_options"]=options
    return services
