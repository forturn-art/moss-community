/** Cordis extension only: mount inside the product's complete official SDK.
 * No Context, Agent Loop, arbitrary subprocess or automatic retry is created.
 */
import { randomUUID } from 'node:crypto';
import { readFile, lstat } from 'node:fs/promises';
import { isDeepStrictEqual } from 'node:util';

const installationScopePattern=/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

// Explicit trusted bridge initialization; snapshot/query never writes a scope.
// Cordis 4.1 journals a tree-side change with its previous entry options.
export async function ensureInstallationScope(ctx, registrationId) {
  const entry=ctx.fiber?.entry, tree=entry?.parent?.tree;
  if(!entry||typeof tree?.filename!=='string'||!tree.filename.endsWith('.json'))return null;
  if(typeof tree.commit!=='function')throw Error('installation_scope_not_persisted');
  const options=entry.options;
  if(options?.config?.registration_id!==registrationId)throw Error('installation_scope_identity_mismatch');
  if(!Object.hasOwn(options,'product_installation_scope')) {
    const legacy={...options};
    options.product_installation_scope=randomUUID();
    tree.commit({id:options.id,group:entry.parent,options,legacy});
  }
  const scope=options.product_installation_scope;
  const id=options.id;
  if(typeof scope!=='string'||!installationScopePattern.test(scope))throw Error('invalid_installation_scope');
  // Include.commit queues persistence. Waiting for the whole tree to flush
  // during registration would also wait for this plugin's own initialization.
  for(let attempt=0;attempt<100;attempt++) {
    if((await lstat(tree.filename)).isSymbolicLink())throw Error('installation_scope_not_persisted');
    const rows=JSON.parse(await readFile(tree.filename,'utf8'));
    const find=items=>Array.isArray(items)?items.flatMap(row=>row?.group?find(row.config):[row]):[];
    const matches=find(rows).filter(row=>row?.id===id&&row.config?.registration_id===registrationId);
    // Include reconciles the persisted tree by replacing options with an
    // equivalent object. Match the actual entry and content across that read.
    if(ctx.fiber.entry!==entry||entry.parent.tree!==tree||entry.options.id!==id
        ||entry.options.config?.registration_id!==registrationId||entry.options.product_installation_scope!==scope
        ||!isDeepStrictEqual(entry.options,options)||matches.length>1)
      throw Error('installation_scope_not_persisted');
    if(matches.length===1&&matches[0].product_installation_scope===scope)return scope;
    await new Promise(resolve=>setTimeout(resolve,20));
  }
  throw Error('installation_scope_not_persisted');
}

export const name = 'product-python-service';
export const inject = ['productPythonExecutor'];

// One gate per program-owned executor in this native Context. No scheduler.
const invocationGates = new WeakMap();
function gate(executor) {
  let state=invocationGates.get(executor);
  if(!state){state={inFlight:new Map(),mutating:null};invocationGates.set(executor,state);}
  return state;
}
export function holdGovernance(executor,registrations=null) {
  if(!executor)return ()=>{};
  const state=gate(executor), targets=registrations===null?null:new Set(registrations);
  const busy=[...state.inFlight].some(([id,count])=>count>0&&(!targets||targets.has(id)));
  if(state.mutating||busy)throw Object.assign(new Error('in_flight_requests'),{code:'in_flight_requests'});
  // null means the pre-existing global migration contract; a Set is scoped reload.
  state.mutating={targets};
  let held=true;
  return ()=>{if(held){held=false;state.mutating=null;}};
}

export function validateOptionalServices(optionalServices) {
  if(!Array.isArray(optionalServices)||optionalServices.length>64||new Set(optionalServices).size!==optionalServices.length
      ||optionalServices.some(service=>typeof service!=='string'||!( /^product\.python\/[a-z][a-z0-9_-]{0,63}$/.test(service)
        ||(!service.startsWith('platform.')&&/^[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)*\.(?:query|invoke)\.v[1-9][0-9]*$/.test(service)))))throw new Error('invalid_optional_python_services');
  return optionalServices;
}

export async function* apply(ctx, config) {
  if (!config || !/^[a-zA-Z0-9_-]{1,100}$/.test(config.registration_id)
      || config.service_name !== 'product.python/'+config.registration_id) {
    throw new Error('invalid_trusted_python_registration');
  }
  const provides=config.provides??[];
  if(!Array.isArray(provides)||new Set(provides).size!==provides.length||provides.some(service=>typeof service!=='string'||! /^[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)*\.v[1-9][0-9]*$/.test(service)))throw new Error('invalid_public_python_interfaces');
  const optionalServices=validateOptionalServices(Object.hasOwn(config,'optional_services')?config.optional_services:[]);
  const executor = ctx.productPythonExecutor;
  const registration_id = config.registration_id;
  const instance_id = randomUUID();
  let active = true;
  // Register cleanup before initialization, including a partial startup failure.
  yield async () => {
    active = false;
    const receipt=await executor.dispose({registration_id, instance_id});
    if(receipt?.disposed!==true)throw Object.assign(new Error('python_instance_draining'),{code:'python_instance_draining'});
  };
  const installation_scope=await ensureInstallationScope(ctx,registration_id);
  await executor.register({registration_id, instance_id});
  // Native children share this Context/scope and Cordis owns their entire lifecycle.
  // Do not await a missing dependency or restart the parent Python registration.
  const optionalFibers=optionalServices.map(service=>({service,fiber:ctx.inject([service],()=>{})}));
  const service = {
    registration_id, instance_id, installation_scope,
    optionalDependencyFibers() {return active?[...optionalFibers]:[];},
    async invoke(ticket) {
      // FiberState.ACTIVE = 2 in the pinned public 4.1.0 contract.
      if (!active || ctx.fiber.state !== 2) throw new Error('native_python_service_inactive');
      if (typeof ticket !== 'string' || ticket.length > 200) throw new Error('invocation_ticket_required');
      const state=gate(executor);
      if(state.mutating&&(!state.mutating.targets||state.mutating.targets.has(registration_id)))throw new Error('native_python_governance_busy');
      state.inFlight.set(registration_id,(state.inFlight.get(registration_id)??0)+1);
      try {return await executor.invoke({ticket, registration_id, instance_id});}
      finally {const count=state.inFlight.get(registration_id)-1;if(count)state.inFlight.set(registration_id,count);else state.inFlight.delete(registration_id);}

    }
  };
  ctx.provide(config.service_name,service);
  for(const interfaceName of provides) {
    // backup.v1 discovers a BackupProvider factory by trusted target_id.
    // A query/invoke ticket service does not implement that extension contract.
    // Keep its declaration; do not advertise a fake runtime implementation.
    if(interfaceName==='backup.v1')continue;
    ctx.provide(interfaceName,service);
  }
}
