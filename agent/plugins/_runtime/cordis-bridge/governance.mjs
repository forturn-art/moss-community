/** Public Cordis Loader projection/control; no second loader or lifecycle loop. */
import { createHash, randomUUID } from 'node:crypto';
import { readFile, realpath } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { isDeepStrictEqual } from 'node:util';
import { setTimeout as delay } from 'node:timers/promises';
import { holdGovernance, validateOptionalServices } from './python-service.mjs';

export const name='product-cordis-governance';
export const inject=['loader'];
const STATES=['PENDING','LOADING','ACTIVE','FAILED','DISPOSED','UNLOADING'];
// Public Context.isolate/symbols.isolate in the pinned Cordis version.
const ISOLATE=Symbol.for('cordis.isolate');
// Cordis 4.1 records the providing Context. locate(undefined) selects the
// loader's own fiber, so a missing provider must never be passed to locate.
const providerFiber=impl=>impl?.ctx?.fiber;
const providerEntry=(loader,fiber)=>fiber ? loader.locate(fiber)??null : null;
const hash=value=>createHash('sha256').update(JSON.stringify(value)).digest('hex');
const fail=code=>{throw Object.assign(new Error(code),{code});};
const cleanModule=name=>typeof name==='string'&& !name.startsWith('file:')&&!path.isAbsolute(name) ? name : 'local-extension';

// Catalog errors cross a generic RPC boundary; emit only bounded, non-content facts.
const catalogErrorTypes = new Map([Error,TypeError,RangeError,SyntaxError,ReferenceError,URIError,EvalError]
  .map(kind=>[kind.prototype,kind.name]));
const catalogNativeStackGetter = Object.getOwnPropertyDescriptor(new Error(),'stack')?.get;
const catalogLocations = ['governance.mjs','python-service.mjs'].map(module=>{
  const url=new URL('./'+module,import.meta.url).href.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');
  return {module,frames:[new RegExp('^\\s*at '+url+':(\\d{1,7}):(\\d{1,7})\\s*$'),
    new RegExp('^\\s*at [^()\\r\\n]+ \\('+url+':(\\d{1,7}):(\\d{1,7})\\)\\s*$')]};
});
function emitCatalogFailure(error) {
  const error_type=catalogErrorTypes.get(Object.getPrototypeOf(error)) || 'unknown';
  const code=Object.getOwnPropertyDescriptor(error,'code')?.value;
  const code_sha256=typeof code==='string' && code.length<=256
    ? createHash('sha256').update(code).digest('hex') : null;
  const locations=[],message=Object.getOwnPropertyDescriptor(error,'message')?.value;
  // Remove the complete header, including message newlines, before trusting any frame.
  if(error_type!=='unknown' && typeof message==='string' && message.length<=4096) {
    const descriptor=Object.getOwnPropertyDescriptor(error,'stack');
    const stack=typeof descriptor?.value==='string' ? descriptor.value
      : catalogNativeStackGetter && descriptor?.get===catalogNativeStackGetter
        ? catalogNativeStackGetter.call(error) : null;
    const header=error_type+': '+message+'\n';
    if(typeof stack==='string' && stack.length<=16384 && stack.startsWith(header)) {
      for(const frame of stack.slice(header.length).split('\n').slice(0,64)) {
        for(const trusted of catalogLocations) {
          const match=trusted.frames.map(pattern=>pattern.exec(frame)).find(Boolean);
          if(!match)continue;
          const line=Number(match[1]),column=Number(match[2]);
          if(line>=1 && line<=1000000 && column>=1 && column<=1000000)
            locations.push({module:trusted.module,line,column});
          break;
        }
        if(locations.length===4)break;
      }
    }
  }
  process.stderr.write('DSH_NATIVE_CATALOG_FAIL '+JSON.stringify({schema_version:1,
    operation:'catalog_apply',error_type,code_sha256,locations})+'\n');
}

export class CordisGovernance {
  constructor(ctx,config) {
    this.ctx=ctx;this.config=config;this.runtime_id=randomUUID();
    this.fibers=new WeakMap();this.generations=new Map();this.scopes=new Map();this.previews=new Map();
    this.queue=Promise.resolve();this.approvedMigrations=new Map();
  }
  root() {
    const rows=[...this.ctx.loader.entries()].filter(e=>e.options.id===this.config.managed_entry_id);
    if(rows.length!==1||!rows[0].subtree)fail('managed_include_unavailable');
    return rows[0];
  }
  instance(fiber,entry_id) {
    if(!fiber)return null;
    // A providing Context can expose a different JS view of the same Fiber.
    // Keep a stable generation for the Loader's current owner only.
    const current=fiber.entry?.fiber;
    if(Number.isSafeInteger(fiber.uid)&&current?.uid===fiber.uid)fiber=current;
    if(!this.fibers.has(fiber)) {
      const generation=(this.generations.get(entry_id)??0)+1;this.generations.set(entry_id,generation);
      this.fibers.set(fiber,{instance_id:randomUUID(),generation});
    }
    const state=STATES[fiber.state];if(!state)fail('unsupported_cordis_state');
    return {...this.fibers.get(fiber),state,raw_state:fiber.state,cordis_version:'4.1.0'};
  }
  scope(symbol) {
    if(!symbol)return null;
    if(!this.scopes.has(symbol))this.scopes.set(symbol,'scope-'+(this.scopes.size+1));
    return this.scopes.get(symbol);
  }
  managed(entry) {return entry.parent.tree===this.root().subtree;}
  revision() {
    // Hash the real configuration, not a parallel product registry or runtime state.
    return hash([...this.ctx.loader.entries()].map(e=>({id:e.id,parent_id:e.parent.ctx.fiber.entry?.id??null,options:e.options})));
  }
  approvedRequest(request) {
    const id=value=>typeof value==='string'&&/^[a-z][a-z0-9_-]{0,63}$/.test(value);
    if(!request||Object.keys(request).sort().join(',')!=='expected_revision,migration_id,new_entries,old_approved_ids'
        ||typeof request.migration_id!=='string'||!/^[A-Za-z0-9_-]{1,100}$/.test(request.migration_id)
        ||!Array.isArray(request.old_approved_ids)||request.old_approved_ids.length>256
        ||request.old_approved_ids.some(value=>!id(value))||new Set(request.old_approved_ids).size!==request.old_approved_ids.length
        ||!Array.isArray(request.new_entries)||!request.new_entries.length||request.new_entries.length>32)fail('invalid_approved_append');
    const module=new URL('./python-service.mjs',import.meta.url), names=[module.href,fileURLToPath(module)];
    const old=new Set(request.old_approved_ids), seen=new Set();
    for(const entry of request.new_entries) {
      if(!entry||Object.keys(entry).some(key=>!['id','name','disabled','inject','config'].includes(key))
          ||!id(entry.id)||old.has(entry.id)||seen.has(entry.id)||!names.includes(entry.name)
          ||(entry.disabled!==undefined&&typeof entry.disabled!=='boolean')||!Array.isArray(entry.inject)
          ||entry.inject.length>65||new Set(entry.inject).size!==entry.inject.length||!entry.inject.includes('productPythonExecutor')
          ||entry.inject.some(value=>typeof value!=='string'||value.length>200)
          ||!entry.config||Object.keys(entry.config).some(key=>!['registration_id','service_name','provides','optional_services'].includes(key))
          ||entry.config.registration_id!==entry.id||entry.config.service_name!=='product.python/'+entry.id
          ||!Array.isArray(entry.config.provides)||new Set(entry.config.provides).size!==entry.config.provides.length
          ||entry.config.provides.some(value=>typeof value!=='string'||!/^[a-z][a-z0-9_-]*(?:\.[a-z][a-z0-9_-]*)*\.v[1-9][0-9]*$/.test(value)))fail('invalid_approved_append');
      try {validateOptionalServices(Object.hasOwn(entry.config,'optional_services')?entry.config.optional_services:[]);}
      catch {fail('invalid_approved_append');}
      seen.add(entry.id);
    }
    return structuredClone(request);
  }
  evolutionRequest(input) {
    if(!input||!['expected_revision,migration_id,new_entries,old_entries','deployment_removed_ids,expected_revision,migration_id,new_entries,old_entries,retired_entries'].includes(Object.keys(input).sort().join(','))
        ||!Array.isArray(input.old_entries)||!input.old_entries.length||input.old_entries.length>256
        ||!Array.isArray(input.new_entries)||!input.new_entries.length||input.new_entries.length>256)fail('invalid_approved_evolution');
    for(const entries of [input.old_entries,input.new_entries]) {
      if(new Set(entries.map(row=>row?.id)).size!==entries.length)fail('invalid_approved_evolution');
      for(let i=0;i<entries.length;i+=32)this.approvedRequest({expected_revision:input.expected_revision,
        migration_id:input.migration_id,old_approved_ids:[],new_entries:entries.slice(i,i+32)});
    }
    const fixed=row=>{row=structuredClone(row);delete row.inject;delete row.disabled;delete row.config.provides;delete row.config.optional_services;return row;};
    const old=new Map(input.old_entries.map(row=>[row.id,row])),next=new Map(input.new_entries.map(row=>[row.id,row]));
    const withdrawn=input.deployment_removed_ids??[],retired=input.retired_entries??{};
    if(!Array.isArray(withdrawn)||withdrawn.length>256||new Set(withdrawn).size!==withdrawn.length
        ||withdrawn.some(id=>typeof id!=='string'||!/^[a-z][a-z0-9_-]{0,63}$/.test(id))
        ||!retired||Array.isArray(retired)||typeof retired!=='object'||Object.keys(retired).length>256)fail('invalid_approved_evolution');
    if(input.old_entries.some(row=>!next.has(row.id)&&!withdrawn.includes(row.id)))fail('invalid_approved_evolution');
    const common=rows=>rows.filter(row=>old.has(row.id)&&next.has(row.id)).map(row=>row.id);
    if(!isDeepStrictEqual(common(input.old_entries),common(input.new_entries)))fail('invalid_approved_evolution');
    for(const [id,saved] of Object.entries(retired)) {
      if(!saved||Object.keys(saved).sort().join(',')!=='declaration,options,parents,position,siblings'
          ||saved.declaration?.id!==id||!Array.isArray(saved.parents)||saved.parents.length>32
          ||saved.parents.some(key=>typeof key!=='string'||!key||key.length>200)
          ||!Number.isSafeInteger(saved.position)||saved.position<0
          ||!Array.isArray(saved.siblings)||saved.siblings.length>4096||new Set(saved.siblings).size!==saved.siblings.length
          ||saved.siblings.some(id=>typeof id!=='string'||!id||id.length>200)
          ||!(saved.options===null||(saved.options?.id===id&&isDeepStrictEqual(this.approvedIdentity(saved.options),this.approvedIdentity(saved.declaration)))))fail('invalid_approved_evolution');
      this.approvedRequest({expected_revision:input.expected_revision,migration_id:input.migration_id,old_approved_ids:[],new_entries:[saved.declaration]});
    }
    const fresh=input.new_entries.filter(row=>!old.has(row.id)&&!retired[row.id]).map(row=>row.id);
    if(fresh.length&&!isDeepStrictEqual(input.new_entries.slice(-fresh.length).map(row=>row.id),fresh))fail('invalid_approved_evolution');
    // 清单第 5 项（Ben 2026-11-10 拍板口径 A：拒绝输入）：disabled 是用户启停
    // 选择，演进清单不得携带与之不同的值。原实现仅在 fixed() 比较时排除该
    // 字段，导致「输入里改 disabled」被静默忽略；这里显式拒绝这类输入，
    // 同时 fixed() 仍负责保留用户实际启停、不把用户选择写进演进差异。
    if(input.old_entries.some(row=>next.has(row.id)&&row.disabled!==next.get(row.id).disabled))fail('invalid_approved_evolution');
    if(input.old_entries.some(row=>next.has(row.id)&&!isDeepStrictEqual(fixed(row),fixed(next.get(row.id))))
        ||input.new_entries.some(row=>!old.has(row.id)&&retired[row.id]&&!isDeepStrictEqual(row,retired[row.id].declaration))
        ||isDeepStrictEqual(input.old_entries,input.new_entries))fail('invalid_approved_evolution');
    return structuredClone(input);
  }
  async evolveApprovedEntries(input) {
    if(input?.catalog_preview) {
      if(Object.keys(input).length!==1)fail('invalid_approved_evolution');
      const run=this.queue.then(()=>this.previewApprovedCatalog(input.catalog_preview));
      this.queue=run.catch(()=>{});return run;
    }
    if(input?.catalog_deployment) {
      if(Object.keys(input).length!==1)fail('invalid_approved_evolution');
      const run=this.queue.then(()=>this.deployApprovedCatalog(input.catalog_deployment)).catch(error=>{
        try { emitCatalogFailure(error); } finally { throw error; }
      });
      this.queue=run.catch(()=>{});return run;
    }
    // Program-only startup transaction. UI/model callers cannot select old/new declarations.
    const request=this.evolutionRequest(input);
    const run=this.queue.then(()=>this.evolveApprovedCommit(request));
    this.queue=run.catch(()=>{});return run;
  }
  async evolveApprovedCommit(request,scope=null,held=false) {
    const payload_hash=hash({old:request.old_entries,entries:request.new_entries,withdrawn:request.deployment_removed_ids??[],retired:request.retired_entries??{}});
    const previous=this.approvedMigrations.get(request.migration_id);
    if(previous&&previous.payload_hash!==payload_hash)fail('migration_payload_conflict');
    if(!previous&&this.approvedMigrations.size>=128)fail('approved_migration_capacity');
    if(request.expected_revision!==this.revision())fail('configuration_revision_conflict');
    const signature=this.lifecycleSignature(),root=this.root(),loader=this.ctx.loader;
    const old=new Map(request.old_entries.map(row=>[row.id,row]));
    const plan=()=>{
      const rows=this.approvedDeclarations();
      const changes=request.new_entries.map(next=>{
        const matches=rows.filter(row=>row.id===next.id||row.config?.registration_id===next.id);
        if(matches.length>1)fail('approved_entry_conflict');
        const actual=matches[0],prior=old.get(next.id);
        if(!actual)return {next,create:!prior&&(!request.retired_entries?.[next.id]||request.retired_entries[next.id].options!==null)}; // A prior user deletion stays deleted.
        const current=this.approvedIdentity(actual),target=this.approvedIdentity(next);
        if(!isDeepStrictEqual(current,target)&&(!prior||!isDeepStrictEqual(current,this.approvedIdentity(prior))))fail('approved_entry_conflict');
        const recovery=actual.product_evolution;
        if(recovery!==undefined&&(Object.keys(recovery??{}).sort().join(',')!=='disabled,migration_id'
            ||recovery.migration_id!==request.migration_id||actual.disabled!==true
            ||!(recovery.disabled===null||typeof recovery.disabled==='boolean'
              ||(recovery.disabled&&Object.keys(recovery.disabled).join(',')==='__jsExpr'&&typeof recovery.disabled.__jsExpr==='string'))))fail('approved_entry_conflict');
        return {next,update:!isDeepStrictEqual(current,target),recovery};
      });
      const ids=new Set(request.new_entries.map(row=>row.id));
      for(const prior of request.old_entries.filter(row=>!ids.has(row.id))) {
        const matches=rows.filter(row=>row.id===prior.id||row.config?.registration_id===prior.id);
        if(matches.length>1)fail('approved_entry_conflict');
        const actual=matches[0],saved=request.retired_entries?.[prior.id];
        let location=null;
        const withdrawn=new Set(request.old_entries.filter(row=>!ids.has(row.id)).map(row=>row.id));
        const locate=(items,parents=[])=>{
          for(let position=0;position<items.length;position++) {
            const row=items[position];
            if(row.id===prior.id)location={parents,position,siblings:items.map(item=>item.id).filter(id=>!withdrawn.has(id))};
            if(row.group||row.name==='cordis:group')locate(row.config,[...parents,row.id]);
          }
        };
        locate(root.subtree.root.data);
        // Only earlier, already absent withdrawals from this exact journal may
        // account for a position shift. Retained siblings and parent stay exact.
        const removedBefore=[...withdrawn].filter(id=>{
          const prior=request.retired_entries?.[id];
          return prior?.options&&isDeepStrictEqual(prior.parents,saved?.parents)
            &&prior.position<saved?.position&&!rows.some(row=>row.id===id||row.config?.registration_id===id);
        }).length;
        if(actual&&(!location||!isDeepStrictEqual(location.parents,saved?.parents)
            ||location.position!==saved?.position-removedBefore||!isDeepStrictEqual(location.siblings,saved?.siblings)))fail('approved_entry_conflict');
        if(!saved||!isDeepStrictEqual(saved.declaration,prior)
            ||actual&&(!isDeepStrictEqual(actual,saved.options)||!isDeepStrictEqual(this.approvedIdentity(actual),this.approvedIdentity(prior))))fail('approved_entry_conflict');
        changes.push({next:prior,remove:!!actual});
      }
      return changes;
    };
    try {plan();} catch(error) {
      if(request.retired_entries&&error.code==='approved_entry_conflict')return this.approvedReceipt(request,{reason:'approved_entry_conflict'});
      throw error;
    }
    const executor=this.ctx.get('productPythonExecutor'),release=held?()=>{}:holdGovernance(executor,scope);
    try {
      if(executor&&(typeof executor.activity!=='function'||Object.entries(await executor.activity()).some(([id,row])=>(row.in_flight>0||row.pending_transport>0||row.pending_providers>0)&&(!scope||scope.includes(id)))))fail('in_flight_requests');
      await this.verifyOwnedStorage(root.subtree);
      if(request.expected_revision!==this.revision())fail('configuration_revision_conflict');
      if(signature!==this.lifecycleSignature())fail('runtime_changed_since_preview');
      const changes=plan();this.approvedMigrations.set(request.migration_id,{payload_hash,adopted:false});
      const added=[],skipped=[];let reason=null,persisted=false;
      try {
        for(const pending of changes) {
          // A preceding lifecycle awaits; revalidate before each later mutation.
          const change=plan().find(row=>row.next.id===pending.next.id);
          if(change.remove) {
            const entry=[...root.subtree.entries()].find(row=>row.options.id===change.next.id);
            if(!entry)fail('approved_entry_conflict');
            entry.parent.tree.remove(entry.options.id);
          } else if(change.create) {
            const saved=request.retired_entries?.[change.next.id];
            let parent=root.id,position=Infinity,options=change.next;
            if(saved) {
              let data=root.subtree.root.data;
              for(const id of saved.parents) {
                const groups=data.filter(row=>row.id===id&&(row.group||row.name==='cordis:group'));
                if(groups.length!==1||!Array.isArray(groups[0].config))fail('approved_entry_conflict');
                data=groups[0].config;
                const entry=[...root.subtree.entries()].find(row=>row.options.id===id);
                if(!entry)fail('approved_entry_conflict');parent=entry.id;
              }
              const restoring=new Set(Object.keys(request.retired_entries));
              if(!isDeepStrictEqual(data.map(row=>row.id).filter(id=>!restoring.has(id)),saved.siblings)
                  ||saved.position>data.length)fail('approved_entry_conflict');
              position=saved.position;options=saved.options;
            }
            added.push(await loader.create(structuredClone(options),parent,position));
          }
          else if(change.update||change.recovery) {
            const entry=[...root.subtree.entries()].find(row=>row.options.id===change.next.id&&row.options.config?.registration_id===change.next.id);
            if(!entry)fail('approved_entry_conflict');
            // Inject-only update does not remount in the pinned Loader. Use its
            // public lifecycle and restore the exact user-owned disabled option.
            const recovery=change.recovery??{migration_id:request.migration_id,
              disabled:entry.options.disabled===undefined?null:structuredClone(entry.options.disabled)};
            const priorFiber=entry.fiber;
            let physicallyDisposed=false;
            try {
              // Persist the original user choice together with the temporary disable.
              // A new process can finish either side of the declaration write.
              await loader.update(entry.id,{disabled:true,product_evolution:recovery});
              await priorFiber?.inertia;
              // Fiber.await() rethrows historical startup errors. The existing
              // executor ledger proves whether this Python owner really drained.
              const activity=await executor.activity();
              if(!activity||typeof activity!=='object'||Array.isArray(activity)
                  ||Object.hasOwn(activity,change.next.id))fail('python_instance_draining');
              physicallyDisposed=true;
              plan(); // An unload may yield to another declaration writer.
              await loader.update(entry.id,{inject:structuredClone(change.next.inject),config:structuredClone(change.next.config)});
            } finally {
              if(!isDeepStrictEqual(entry.options.product_evolution,recovery)||entry.options.disabled!==true)fail('approved_entry_conflict');
              // Preserve the durable recovery marker and disabled choice while
              // physical cleanup is incomplete; never remount a retained owner.
              if(physicallyDisposed)await loader.update(entry.id,{disabled:recovery.disabled,product_evolution:null});
            }
          } else skipped.push({id:change.next.id,reason:'existing_preserved'});
        }
        await loader.await();
      } catch(error) {reason=error.code??'approved_evolution_failed';}
      try {await this.verifyPersistence(root.subtree);persisted=true;}catch {reason??='approved_configuration_not_persisted';}
      if(!reason) {
        // Re-read the actual tree after asynchronous lifecycle/persistence work.
        if(plan().some(change=>change.create||change.update||change.recovery||change.remove))reason='approved_evolution_not_consumed';
      }
      const adopted=persisted&&!reason;
      if(adopted)this.approvedMigrations.set(request.migration_id,{payload_hash,adopted:true});
      return this.approvedReceipt(request,{added,skipped,persisted,adopted,reason});
    } finally {release();}
  }
  catalogPlan(input,preview=false) {
    const request=structuredClone(input);
    const common='changed,expected_revision,expires,migration_id,new_catalog_sha256,new_entries,old_catalog_sha256,old_entries,owner,runtime_id';
    const fields=preview?common:'affected,'+common.replace('expires,','expires,generations,');
    if(!request||Object.keys(request).sort().join(',')!==fields
        ||!Array.isArray(request.old_entries)||!Array.isArray(request.new_entries)
        ||!Array.isArray(request.changed)||!request.changed.length
        ||new Set(request.changed).size!==request.changed.length
        ||(!preview&&(!Array.isArray(request.affected)||new Set(request.affected).size!==request.affected.length))
        ||typeof request.owner!=='string'||!/^[0-9a-f]{64}$/.test(request.owner)
        ||![request.old_catalog_sha256,request.new_catalog_sha256].every(x=>typeof x==='string'&&/^[0-9a-f]{64}$/.test(x))
        ||!Number.isSafeInteger(request.expires)||Date.now()>=request.expires
        ||request.expires>Date.now()+61000||request.runtime_id!==this.runtime_id)fail('invalid_approved_evolution');
    for(const rows of [request.old_entries,request.new_entries])
      for(const row of rows)this.approvedRequest({migration_id:request.migration_id,expected_revision:request.expected_revision,old_approved_ids:[],new_entries:[row]});
    const old=new Map(request.old_entries.map(row=>[row.id,row]));
    const next=new Map(request.new_entries.map(row=>[row.id,row]));
    const removed=[...old.keys()].filter(id=>!next.has(id)).sort();
    if(removed.length) {
      if(!isDeepStrictEqual(removed,[...request.changed].sort())
          ||!isDeepStrictEqual(request.old_entries.filter(row=>next.has(row.id)),request.new_entries))fail('invalid_approved_evolution');
    } else if(request.changed.some(id=>!next.has(id)))fail('invalid_approved_evolution');
    const affected=new Set(request.changed);
    while(true) {
      const prior=affected.size,provides=new Set();
      for(const rows of [request.old_entries,request.new_entries])
        for(const row of rows)if(affected.has(row.id))
          for(const service of [row.config.service_name,...row.config.provides])provides.add(service);
      for(const rows of [request.old_entries,request.new_entries])
        for(const row of rows)if([...row.inject,...(row.config.optional_services??[])].some(name=>provides.has(name)))affected.add(row.id);
      if(prior===affected.size)break;
    }
    if(removed.length&&affected.size!==removed.length)fail('active_dependents');
    if(!preview&&!isDeepStrictEqual([...affected].sort(),[...request.affected].sort()))fail('invalid_approved_evolution');
    return {request,affected,old,next,removed};
  }
  previewApprovedCatalog(input) {
    const {request,affected}=this.catalogPlan(input,true);
    if(this.revision()!==request.expected_revision)fail('configuration_revision_conflict');
    const snapshot=this.snapshot(),scope=[...affected].sort(),generations={};
    for(const id of scope) {
      const rows=snapshot.nodes.filter(row=>row.registration_id===id);
      if(rows.length>1)fail('runtime_changed_since_preview');
      generations[id]=rows[0]?.execution_instance_id??null;
    }
    const payload={request,affected:scope,generations};
    return {schema_version:1,...payload,fingerprint:hash(payload)};
  }
  async deployApprovedCatalog(input) {
    // This door is reachable only through the existing program-owned private
    // evolution RPC. The public UI preview/apply API never accepts declarations.
    const {request,affected,old,next,removed}=this.catalogPlan(input);
    const fence=()=>{
      if(this.revision()!==request.expected_revision)fail('configuration_revision_conflict');
      if(Date.now()>=request.expires)fail('preview_missing_or_expired');
      const current=this.snapshot();
      for(const id of affected) {
        const rows=current.nodes.filter(row=>row.registration_id===id);
        if(rows.length>1||(rows[0]?.execution_instance_id??null)!==(request.generations[id]??null))fail('runtime_changed_since_preview');
      }
    };
    fence();
    const executor=this.ctx.get('productPythonExecutor'),scope=[...affected].sort(),release=holdGovernance(executor,scope);
    try {
      const activity=await executor.activity();
      if(Object.entries(activity).some(([id,row])=>affected.has(id)&&(row.in_flight>0||row.pending_transport>0||row.pending_providers>0)))fail('in_flight_requests');
      await this.verifyOwnedStorage(this.root().subtree);fence();
      const loader=this.ctx.loader,root=this.root();
      const entries=[...root.subtree.entries()].filter(row=>affected.has(row.options.config?.registration_id));
      // Validate identities before touching a native lifecycle. A user-deleted
      // prior entry stays absent; group, isolation and disabled remain owned by UI.
      for(const entry of entries) {
        const id=entry.options.config.registration_id;
        if(!isDeepStrictEqual(this.approvedIdentity(entry.options),this.approvedIdentity(old.get(id)))
            &&(!next.has(id)||!isDeepStrictEqual(this.approvedIdentity(entry.options),this.approvedIdentity(next.get(id)))))fail('approved_entry_conflict');
        if(removed.length&&(entry.options.product_retired!==true||entry.options.disabled!==true
            ||(entry.fiber&&STATES[entry.fiber.state]!=='DISPOSED')))fail('plugin_not_retired');
        const recovery=entry.options.product_evolution;
        if(recovery&&(recovery.migration_id!==request.migration_id||entry.options.disabled!==true))fail('approved_entry_conflict');
      }
      await executor.preflight({registrations:scope,target_registrations:null,phase:'catalog_commit',
        binding:{preview_id:request.migration_id,owner:request.owner,runtime_id:request.runtime_id,
          revision:request.expected_revision,expires:request.expires},candidates:{}});
      fence();
      if(removed.length) {
        for(const entry of entries)entry.parent.tree.remove(entry.options.id);
        await loader.await();
        await this.verifyPersistence(root.subtree);
        const snapshot=this.snapshot();
        if(snapshot.nodes.some(row=>affected.has(row.registration_id)))fail('approved_evolution_not_consumed');
        return {schema_version:1,application:'applied',adopted:true,persisted:true,reason:null,
          config_revision:snapshot.config_revision,catalog_sha256:request.new_catalog_sha256,snapshot};
      }
      let reason=null,adopted=false,persisted=false;
      try {
        // Persist native recovery choices before the first unload, including a
        // same-entry declaration whose config itself is byte-for-byte unchanged.
        for(const entry of [...entries].reverse()) {
          const recovery=entry.options.product_evolution??{migration_id:request.migration_id,
            disabled:entry.options.disabled===undefined?null:structuredClone(entry.options.disabled)};
          const fiber=entry.fiber;
          await loader.update(entry.id,{disabled:true,product_evolution:recovery});
          await fiber?.inertia;
        }
        await this.awaitTargets(entries.map(row=>row.id));
        const currentRevision=this.revision();
        const pureAppend=request.new_entries.length>request.old_entries.length
          &&isDeepStrictEqual(request.new_entries.slice(0,request.old_entries.length),request.old_entries);
        if(pureAppend) {
          const append=this.approvedRequest({migration_id:request.migration_id,expected_revision:currentRevision,
            old_approved_ids:[...old.keys()],new_entries:request.new_entries.slice(request.old_entries.length)});
          const receipt=await this.appendApprovedCommit(append,scope,true);
          if(!receipt.adopted)fail(receipt.reason??'approved_append_failed');
        } else if(!isDeepStrictEqual(request.old_entries,request.new_entries)) {
          const evolution=this.evolutionRequest({migration_id:request.migration_id,expected_revision:currentRevision,
            old_entries:request.old_entries,new_entries:request.new_entries});
          const receipt=await this.evolveApprovedCommit(evolution,scope,true);
          if(!receipt.adopted)fail(receipt.reason??'approved_evolution_failed');
        }
        // Identical entries deliberately use only this scoped Loader lifecycle.
        // Passing them to evolutionRequest would be a protocol violation.
        adopted=true;
      } catch(error) {reason=error.code??'catalog_application_failed';}
      finally {
        for(const entry of entries) {
          const recovery=entry.options.product_evolution;
          if(!recovery)continue;
          if(recovery.migration_id!==request.migration_id||entry.options.disabled!==true)fail('approved_entry_conflict');
          try {await loader.update(entry.id,{disabled:recovery.disabled,product_evolution:null});}
          catch(error) {reason??=error.code??'native_initialization_failed';}
        }
        try {await this.awaitTargets([...root.subtree.entries()].filter(row=>affected.has(row.options.config?.registration_id)).map(row=>row.id));}
        catch(error) {reason??=error.code??'native_initialization_failed';}
        try {await this.verifyPersistence(root.subtree);persisted=true;}catch {reason??='approved_configuration_not_persisted';}
        // A failed initializer is an honest native FAILED receipt, not an RPC
        // transport failure. Unrestored operator intent still requires recovery.
        if(entries.some(entry=>entry.options.product_evolution))adopted=false;
      }
      const snapshot=this.snapshot();
      const failed=snapshot.nodes.some(row=>affected.has(row.registration_id)&&row.effective_enabled&&row.instance?.state!=='ACTIVE');
      return {schema_version:1,application:adopted&&persisted&&!reason&&!failed?'applied':'failed',
        adopted,persisted,reason:reason??(failed?'native_initialization_failed':null),
        config_revision:snapshot.config_revision,catalog_sha256:request.new_catalog_sha256,snapshot};
    } finally {release();}
  }
  approvedDeclarations() {
    const rows=[], ids=new Set(), registrations=new Set();
    const visit=(data,depth=0)=>{
      if(!Array.isArray(data)||depth>32)fail('approved_configuration_unobservable');
      for(const row of data) {
        if(!row||typeof row.id!=='string'||row.name==='cordis:include')fail('approved_configuration_unobservable');
        const registration=row.config?.registration_id;
        if(ids.has(row.id)||(typeof registration==='string'&&registrations.has(registration)))fail('approved_entry_conflict');
        ids.add(row.id);if(typeof registration==='string')registrations.add(registration);rows.push(row);
        if(rows.length>4096)fail('approved_configuration_unobservable');
        if(row.group||row.name==='cordis:group')visit(row.config,depth+1);
      }
    };
    visit(this.root().subtree.root.data);return rows;
  }
  approvedIdentity(row) {
    // Display, desired disabled state, grouping and isolation remain user-owned.
    return {id:row.id,name:row.name,inject:row.inject,config:row.config};
  }
  approvedMatches(entry,rows) {
    const matches=rows.filter(row=>row.id===entry.id||row.config?.registration_id===entry.id);
    if(matches.length>1||(matches[0]&&!isDeepStrictEqual(this.approvedIdentity(matches[0]),this.approvedIdentity(entry))))fail('approved_entry_conflict');
    return matches[0]??null;
  }
  approvedReceipt(request,{added=[],skipped=[],persisted=false,adopted=false,reason=null,replayed=false}={}) {
    const snapshot=this.snapshot(), ownedEntries=[...this.root().subtree.entries()];
    const states=request.new_entries.map(entry=>{
      const matches=ownedEntries.filter(row=>row.options.id===entry.id&&row.options.config?.registration_id===entry.id);
      if(matches.length>1)fail('approved_entry_conflict');
      const node=matches[0]?snapshot.nodes.find(row=>row.entry_id===matches[0].id):null;
      return {id:entry.id,entry_id:node?.entry_id??null,state:node?.instance?.state??null,desired_enabled:node?.desired_enabled??null};
    });
    const ready=states.every(row=>row.entry_id&&(row.desired_enabled===false||row.state==='ACTIVE'));
    return {schema_version:1,migration_id:request.migration_id,config_revision:snapshot.config_revision,
      application:adopted&&ready?'applied':'failed',reason:reason??(ready?null:'approved_entry_not_ready'),
      adopted,persisted,readiness:{status:ready?'ready':'not_ready',reason:ready?null:'native_entry_not_ready'},
      added,skipped,states,replayed,snapshot};
  }
  async appendApprovedEntries(input) {
    // Called only by the program-owned startup door, never preview/apply or UI.
    const request=this.approvedRequest(input);
    const run=this.queue.then(()=>this.appendApprovedCommit(request));
    this.queue=run.catch(()=>{});return run;
  }
  async appendApprovedCommit(request,scope=null,held=false) {
    const payload_hash=hash({old:request.old_approved_ids.toSorted(),entries:request.new_entries});
    const previous=this.approvedMigrations.get(request.migration_id);
    if(previous&&previous.payload_hash!==payload_hash)fail('migration_payload_conflict');
    if(previous?.adopted)return this.approvedReceipt(request,{adopted:true,persisted:true,replayed:true,
      skipped:request.new_entries.map(entry=>({id:entry.id,reason:'already_adopted'}))});
    if(!previous&&this.approvedMigrations.size>=128)fail('approved_migration_capacity');
    if(request.expected_revision!==this.revision())fail('configuration_revision_conflict');
    const signature=this.lifecycleSignature(), root=this.root(), loader=this.ctx.loader;
    const rows=this.approvedDeclarations();
    for(const entry of request.new_entries)this.approvedMatches(entry,rows);
    const executor=this.ctx.get('productPythonExecutor'), release=held?()=>{}:holdGovernance(executor,scope);
    try {
      if(executor&&(typeof executor.activity!=='function'||Object.entries(await executor.activity()).some(([id,row])=>(row.in_flight>0||row.pending_transport>0||row.pending_providers>0)&&(!scope||scope.includes(id)))))fail('in_flight_requests');
      await this.verifyOwnedStorage(root.subtree);
      if(request.expected_revision!==this.revision())fail('configuration_revision_conflict');
      if(signature!==this.lifecycleSignature())fail('runtime_changed_since_preview');
      this.approvedMigrations.set(request.migration_id,{payload_hash,adopted:false});
      const added=[], skipped=[];let reason=null,persisted=false;
      try {
        for(const entry of request.new_entries) {
          if(this.approvedMatches(entry,this.approvedDeclarations())) {skipped.push({id:entry.id,reason:'existing_preserved'});continue;}
          // Loader.create overwrites identical ids, so no await may split this check/create.
          added.push(await loader.create(structuredClone(entry),root.id));
        }
        await loader.await();
      } catch(error) {reason=error.code==='approved_entry_conflict'?error.code:'approved_append_failed';}
      try {await this.verifyPersistence(root.subtree);persisted=true;}
      catch(error) {reason='configuration_persistence_unverified';}
      const configured=this.approvedDeclarations();
      const adopted=persisted&&request.new_entries.every(entry=>!!this.approvedMatches(entry,configured));
      // Receipt only; A's owned marker carries adoption across restart.
      this.approvedMigrations.set(request.migration_id,{payload_hash,adopted});
      return this.approvedReceipt(request,{added,skipped,persisted,adopted,reason});
    } finally {release();}
  }
  optionalDependencies(entry) {
    const names=entry.options.config?.optional_services??[];
    if(!Array.isArray(names)||!names.length)return [];
    const service=entry.fiber?.state===2?entry.ctx.get(entry.options.config.service_name):null;
    const children=typeof service?.optionalDependencyFibers==='function'?service.optionalDependencyFibers():[];
    return names.map(name=>{
      const child=children.find(row=>row.service===name)?.fiber;
      // Pending/unloading children may retain an older store; it is never a binding.
      const impl=child?.state===2?child.store?.[name]:null;
      return {service:name,required:false,impl,scope:child?.ctx[ISOLATE]?.[name],
        status:!child?'unchecked':providerFiber(impl)?.state===2?'bound':'missing'};
    });
  }
  async settleStartup({timeout_ms}={}) {
    if(!Number.isSafeInteger(timeout_ms)||timeout_ms<1||timeout_ms>3600000)fail('invalid_startup_timeout');
    // Observe the official loader's current work; never restart or promote a fiber.
    let timer;
    try {
      const settled=await Promise.race([
        this.ctx.loader.await().then(()=>true),
        new Promise(resolve=>{timer=setTimeout(()=>resolve(false),timeout_ms);})
      ]);
      return {settled,snapshot:this.snapshot()};
    } finally {clearTimeout(timer);}
  }
  executionBinding(entry) {
    const registration=entry.options.config?.registration_id;
    const scopeMap=entry.ctx[ISOLATE],store=this.ctx.reflect.store;
    const executionService=typeof registration==='string'?'product.python/'+registration:null;
    const scope=executionService ? scopeMap?.[executionService] : undefined;
    const executionImpl=scope ? store[scope] : null;
    // Governance Fiber identity and Python execution identity must agree.
    const provider=providerFiber(executionImpl);
    const executionInstance=(entry.fiber?.state===2&&provider?.state===2
      &&provider.entry===entry&&Number.isSafeInteger(provider.uid)&&provider.uid===entry.fiber.uid
      &&executionImpl.isolate===scope
      &&executionImpl.value?.registration_id===registration
      &&typeof executionImpl.value?.instance_id==='string')?executionImpl.value.instance_id:null;
    return {registration_id:typeof registration==='string'?registration:null,
      execution_instance_id:executionInstance,
      installation_scope:executionInstance
        &&executionImpl.value?.installation_scope===entry.options.product_installation_scope
        &&typeof entry.options.product_installation_scope==='string'
        ?entry.options.product_installation_scope:null};
  }
  registrations(request) {
    const ids=request?.registration_ids;
    if(!request||Object.keys(request).length!==1||!Array.isArray(ids)||!ids.length||ids.length>32
      ||ids.some(id=>typeof id!=='string'||!/^[a-z][a-z0-9_-]{0,63}$/.test(id))
      ||new Set(ids).size!==ids.length)fail('invalid_registration_selection');
    const selected=new Map(ids.map(id=>[id,[]]));
    for(const entry of this.ctx.loader.entries()) {
      const matches=selected.get(entry.options.config?.registration_id);
      if(matches)matches.push(entry);
    }
    const registrations=ids.map(registration_id=>{
      const entries=selected.get(registration_id);
      if(entries.length!==1)return {registration_id,presence:entries.length?'conflict':'absent',
        desired_enabled:null,effective_enabled:null,retired:null,state:null,generation:null,execution_instance_id:null};
      const entry=entries[0],instance=this.instance(entry.fiber,entry.id);
      return {registration_id,presence:'present',desired_enabled:!entry.options.disabled,effective_enabled:!entry.disabled,
        retired:entry.options.product_retired===true,state:instance?.state??null,generation:instance?.generation??null,
        execution_instance_id:this.executionBinding(entry).execution_instance_id};
    });
    return {schema_version:1,config_revision:this.revision(),runtime_id:this.runtime_id,registrations};
  }
  snapshot() {
    const loader=this.ctx.loader, store=this.ctx.reflect.store, ownedRoot=this.root();
    const nodes=[...loader.entries()].map(entry=>{
      const instance=this.instance(entry.fiber,entry.id);
      const scopeMap=entry.ctx[ISOLATE];
      const providers=Reflect.ownKeys(store).map(key=>({key,impl:store[key]}));
      const dependencies=Object.keys(entry.fiber?.inject??entry.options.inject??{}).map(service=>{
        // Array declarations are normalized by a created Fiber; never infer an array index as a service.
        const impl=store[scopeMap?.[service]];
        const fiber=providerFiber(impl);
        const provider_entry_id=providerEntry(loader,fiber);
        return {service,required:true,provider_entry_id,
          provider_instance_id:this.instance(fiber,provider_entry_id??'root')?.instance_id??null,
          status:fiber?.state===2?'bound':'missing',scope:this.scope(scopeMap?.[service])};
      });
      const provides=providers.filter(({impl})=>providerEntry(loader,providerFiber(impl))===entry.id)
        .map(({key,impl})=>({service:impl.name,scope:this.scope(key)}));
      const parent=entry.parent.ctx.fiber.entry;
      const rawInject=entry.options.inject;
      if(!entry.fiber&&Array.isArray(rawInject)) {
        dependencies.splice(0,dependencies.length,...rawInject.map(service=>({service,required:true,
          provider_entry_id:null,provider_instance_id:null,status:'unchecked',scope:null})));
      }
      dependencies.push(...this.optionalDependencies(entry).map(dep=>{
        const fiber=providerFiber(dep.impl);
        const provider_entry_id=providerEntry(loader,fiber);
        return {service:dep.service,required:false,provider_entry_id,
          provider_instance_id:this.instance(fiber,provider_entry_id??'root')?.instance_id??null,
          status:dep.status,scope:this.scope(dep.scope)};
      }));
      const binding=this.executionBinding(entry);
      return {entry_id:entry.id,label:entry.options.product_label??entry.options.id,
        ...binding,
        parent_id:parent?.id??null,node_type:entry.subgroup?'group':'plugin',module_name:cleanModule(entry.options.name),
        desired_enabled:!entry.options.disabled,effective_enabled:!entry.disabled,
        retired:entry.options.product_retired===true,
        read_only_reason:entry===ownedRoot?'product_root_protected':entry.parent.tree===ownedRoot.subtree?null:'official_profile_read_only',
        instance,observation:{status:instance?'fresh':'no_instance',reason:instance?null:'not_created'},
        dependencies,provides,isolation:Object.entries(entry.options.isolate??{}).map(([service])=>({service,scope:this.scope(scopeMap?.[service])})),
        availability:{status:'unchecked',reason:'business_health_not_checked',checked_at:null},
        access:{status:'unchecked',mounted:null}};
    });
    return {schema_version:1,config_revision:this.revision(),runtime_id:this.runtime_id,
      observed_at:new Date().toISOString(),observation:{status:'fresh',reason:null},nodes};
  }
  pythonEntry(registration_id) {
    if(typeof registration_id!=='string')fail('python_registration_required');
    const entries=[...this.ctx.loader.entries()].filter(entry=>entry.options.config?.registration_id===registration_id);
    if(entries.some(entry=>entry.options.product_retired===true))fail('plugin_retired');
    if(entries.length!==1||entries[0].fiber?.state!==2)fail('native_python_service_unavailable');
    return entries[0];
  }
  invoke({registration_id,ticket}) {
    const entry=this.pythonEntry(registration_id);
    const service=entry.ctx.get('product.python/'+registration_id);
    if(!service||service.registration_id!==registration_id||typeof service.invoke!=='function')fail('native_python_service_unavailable');
    return service.invoke(ticket);
  }
  peerBindings({registration_id}) {
    const entry=this.pythonEntry(registration_id);
    const bindings=Object.keys(entry.fiber.inject).map(interfaceName=>{
      // Fiber.store is the pinned public snapshot of the actual injected implementation.
      const impl=entry.fiber.store?.[interfaceName];
      const fiber=providerFiber(impl);
      const provider=impl?.value?.registration_id;
      return {interface:interfaceName,kind:typeof provider==='string'?'plugin':'platform',
        provider:provider??null,status:fiber?.state===2?'bound':'missing',
        provider_entry_id:providerEntry(this.ctx.loader,fiber),
        scope:this.scope(entry.ctx[ISOLATE]?.[interfaceName])};
    });
    bindings.push(...this.optionalDependencies(entry).map(dep=>({
      interface:dep.service,kind:'plugin',provider:dep.impl?.value?.registration_id??null,
      required:false,status:dep.status,provider_entry_id:providerEntry(this.ctx.loader,providerFiber(dep.impl)),
      scope:this.scope(dep.scope)})));
    return {bindings};
  }
  lifecycleSignature() {
    return hash([...this.ctx.loader.entries()].map(e=>[e.id,e.fiber?.uid,e.fiber?.state]));
  }
  async awaitTargets(entryIds) {
    const ids=new Set(entryIds),loader=this.ctx.loader;
    // update() awaits target imports. Observe only public target Fiber transitions;
    // PENDING with no lifecycle work is already settled, never promoted here.
    const failures=[];
    while(true) {
      const fibers=[...loader.entries()].filter(entry=>ids.has(entry.id)).map(entry=>entry.fiber).filter(Boolean);
      const pending=fibers.filter(fiber=>fiber.inertia);
      if(!pending.length)break;
      const results=await Promise.allSettled(pending.map(fiber=>fiber.await()));
      failures.push(...results.filter(result=>result.status==='rejected').map(result=>result.reason));
    }
    if(failures.length)throw failures[0];
  }
  async preview(request,ownerKey) {
    if(typeof ownerKey!=='string'||!ownerKey)fail('trusted_management_identity_required');
    const snapshot=this.snapshot();
    if(request.expected_revision!==snapshot.config_revision)fail('configuration_revision_conflict');
    const operation=request.operation;
    if(Object.hasOwn(request,'cascade')&&typeof request.cascade!=='boolean')fail('invalid_cascade');
    if(request.cascade&&operation!=='disable')fail('cascade_requires_disable');
    if(!['create','move','isolate','remove','enable','disable','reload','retire','restore'].includes(operation))fail('invalid_operation');
    const root=this.root(), loader=this.ctx.loader;
    const entry=operation==='create'?null:loader.resolve(request.entry_id);
    if(entry&&!this.managed(entry))fail('entry_not_product_managed');
    if(entry?.options.product_retired===true&&['enable','reload'].includes(operation))fail('plugin_retired');
    if(['retire','restore'].includes(operation)&&(!entry||entry.subgroup))fail('retirement_requires_plugin_entry');
    if(operation==='restore'&&entry.options.product_retired!==true)fail('plugin_not_retired');
    const parent=['create','move'].includes(operation)?loader.resolve(request.parent_id??root.id):null;
    if(parent&&(parent!==root&&!this.managed(parent)||!parent.subgroup))fail('invalid_managed_parent');
    const blocking_reasons=[];
    if(operation==='create'&& (typeof request.name!=='string'||!request.name.trim()||request.name.length>80))fail('invalid_group_name');
    if(operation==='move'&&(!Object.hasOwn(request,'parent_id')||typeof request.parent_id!=='string'))fail('parent_id_required');
    const descendants=(target)=>{
      const ids=new Set([target.id]);let changed=true;
      while(changed){changed=false;for(const node of snapshot.nodes)if(ids.has(node.parent_id)&&!ids.has(node.entry_id)){ids.add(node.entry_id);changed=true;}}
      return ids;
    };
    const affected=entry?descendants(entry):new Set();
    if(operation==='move'&&affected.has(parent.id))fail('group_cycle');
    if(operation==='remove'&&entry.subgroup?.data.length)blocking_reasons.push('group_not_empty');
    if(operation==='isolate') {
      if(typeof request.service!=='string'||!request.service||['__proto__','constructor','prototype'].includes(request.service)||typeof request.scope!=='string'||!request.scope.trim()||request.scope.length>80)fail('invalid_service_scope');
      const known=snapshot.nodes.filter(node=>affected.has(node.entry_id)).flatMap(node=>[...node.dependencies,...node.provides]);
      if(!known.some(dep=>dep.service===request.service))fail('service_not_in_group');
    }
    // Preserve explicit owner/subtree selection before expanding required consumers.
    const targetRegistrations=operation==='reload'?snapshot.nodes.filter(node=>affected.has(node.entry_id)&&node.registration_id).map(node=>node.registration_id):null;
    const consumerIds=new Set();
    if(operation==='reload') {
      let changed=true;
      while(changed) {
        changed=false;
        for(const node of snapshot.nodes)if(!affected.has(node.entry_id)&&node.dependencies.some(dep=>{
          if(!dep.required)return false;
          if(dep.provider_entry_id)return affected.has(dep.provider_entry_id);
          // A failed provider publishes no implementation. Retain only matching
          // trusted Loader declarations in the same real isolation scope for the
          // maintenance closure; this never selects a callable replacement.
          return [...loader.entries()].some(provider=>affected.has(provider.id)
            &&[provider.options.config?.service_name,...(provider.options.config?.provides??[])].includes(dep.service)
            &&this.scope(provider.ctx[ISOLATE]?.[dep.service])===dep.scope);
        })) {
          affected.add(node.entry_id);consumerIds.add(node.entry_id);changed=true;
        }
      }
    } else for(const node of snapshot.nodes)if(node.dependencies.some(dep=>affected.has(dep.provider_entry_id)))consumerIds.add(node.entry_id);
    const disableTargets=new Set(affected);
    if(operation==='disable'||operation==='retire') {
      // Only ACTIVE required consumers join the explicit stop closure. Optional
      // consumers remain enabled and retain the ordinary unavailable dependency.
      let changed=true;
      while(changed) {
        changed=false;
        for(const node of snapshot.nodes)if(!disableTargets.has(node.entry_id)
          &&node.instance?.state==='ACTIVE'&&node.dependencies.some(dep=>dep.required&&disableTargets.has(dep.provider_entry_id))) {
          disableTargets.add(node.entry_id);consumerIds.add(node.entry_id);changed=true;
        }
      }
      if(disableTargets.size>affected.size&&!request.cascade)blocking_reasons.push('active_dependents');
    }
    const consumers=snapshot.nodes.filter(node=>consumerIds.has(node.entry_id));
    const registrations=operation==='reload'?snapshot.nodes.filter(node=>affected.has(node.entry_id)&&node.registration_id).map(node=>node.registration_id):null;
    const executor=this.ctx.get('productPythonExecutor');
    if(entry&&executor) {
      if(typeof executor.activity!=='function')blocking_reasons.push('invocation_activity_unverified');
      else {const activity=await executor.activity();if(Object.entries(activity).some(([id,row])=>(row.in_flight>0||row.pending_transport>0||row.pending_providers>0)&&(!registrations||registrations.includes(id))))blocking_reasons.push('in_flight_requests');}
    }
    const preview_id=randomUUID(), expires_at=new Date(Date.now()+60000).toISOString();
    for(const [key,value] of this.previews)if(value.expires<Date.now())this.previews.delete(key);
    if(this.previews.size>=128)fail('preview_capacity');
    const binding={preview_id,owner:ownerKey,runtime_id:this.runtime_id,revision:snapshot.config_revision,expires:Date.parse(expires_at)};
    let candidates={};
    if(operation==='reload'&&executor&&!blocking_reasons.length) {
      try {candidates=(await executor.preflight({registrations:registrations??[],target_registrations:targetRegistrations,phase:'inspect',binding,candidates:{}})).checked;}
      catch {fail('reload_candidate_invalid');}
    }
    const response={preview_id,expected_revision:snapshot.config_revision,runtime_id:this.runtime_id,operation,
      changes:[{operation,entry_id:entry?.id??null,parent_id:parent?.id??null}],
      affected_consumers:consumers.map(node=>({entry_id:node.entry_id,state:node.instance?.state??null})),
      reload:[...new Set([...affected,...consumers.map(node=>node.entry_id)])],blocking_reasons,expires_at,
      candidates:Object.fromEntries(Object.entries(candidates).map(([id,row])=>[id,{version:row.version,fingerprint:row.fingerprint}]))};
    this.previews.set(preview_id,{ownerKey,request:structuredClone(request),response,registrations,targetRegistrations,binding,candidates,disableTargets:[...disableTargets],expires:Date.parse(expires_at),lifecycle:this.lifecycleSignature()});
    return response;
  }
  apply(request,ownerKey) {
    const run=this.queue.then(()=>this.commit(request,ownerKey));
    this.queue=run.catch(()=>{});return run;
  }
  async commit(request,ownerKey) {
    const preview=this.previews.get(request.preview_id);
    if(!preview||preview.ownerKey!==ownerKey||preview.expires<Date.now())fail('preview_missing_or_expired');
    if(request.expected_revision!==preview.response.expected_revision||this.revision()!==request.expected_revision)fail('configuration_revision_conflict');
    if(this.lifecycleSignature()!==preview.lifecycle)fail('runtime_changed_since_preview');
    if(preview.response.blocking_reasons.length)fail('preview_blocked');
    const executor=this.ctx.get('productPythonExecutor');
    const release=holdGovernance(executor,preview.registrations??null);
    let staged=false;
    try {
      if(executor&&(typeof executor.activity!=='function'||Object.entries(await executor.activity()).some(([id,row])=>(row.in_flight>0||row.pending_transport>0||row.pending_providers>0)&&(!preview.registrations||preview.registrations.includes(id)))))fail('in_flight_requests');
      await this.verifyOwnedStorage(this.root().subtree);
      if(preview.request.operation==='reload'&&executor) {
        try {await executor.preflight({registrations:preview.registrations??[],target_registrations:preview.targetRegistrations,phase:'stage',binding:preview.binding,candidates:preview.candidates});staged=true;}
        catch {fail('reload_candidate_invalid');}
      }
      // No await between this last fence and issuing the native mutation.
      if(preview.expires<Date.now())fail('preview_missing_or_expired');
      if(this.revision()!==request.expected_revision)fail('configuration_revision_conflict');
      if(this.lifecycleSignature()!==preview.lifecycle)fail('runtime_changed_since_preview');
      this.previews.delete(request.preview_id);
      const change=preview.request, loader=this.ctx.loader, root=this.root();
      const old=[...loader.entries()].filter(e=>preview.response.reload.includes(e.id)).map(e=>e.fiber).filter(Boolean);
      const beforeSnapshot=this.snapshot();
      const beforeReload=change.operation==='reload'?beforeSnapshot.nodes.find(node=>node.entry_id===change.entry_id):null;
      const mutationIds=new Set(change.operation==='disable'&&change.cascade?preview.disableTargets:[change.entry_id]);
      const mutationFacts=snapshot=>snapshot.nodes.filter(node=>mutationIds.has(node.entry_id)).map(node=>[
        node.entry_id,node.desired_enabled,node.effective_enabled,node.retired??false,node.instance?.instance_id??null,node.execution_instance_id??null]);
      const beforeFacts=hash(mutationFacts(beforeSnapshot));
      // 清单第 4 项：create 产生的是新 ID（product-group-<uuid>），不在
      // mutationIds 中，仅比较 mutationFacts 会让「成功创建」被算成 changed=false。
      // 同时记录全量 entry_id 集合，按「新增/删除节点」或「目标节点事实变化」判定。
      const beforeIds=hash([...beforeSnapshot.nodes.map(node=>node.entry_id)].sort());
      let failure=null;
      try {
        switch(change.operation) {
          case 'create':await loader.create({id:'product-group-'+randomUUID(),name:'cordis:group',group:true,config:[],product_label:change.name.trim()},change.parent_id??root.id);break;
          case 'move':await loader.update(change.entry_id,{},change.parent_id);break;
          case 'isolate': {
            const entry=loader.resolve(change.entry_id);
            await loader.update(change.entry_id,{isolate:{...entry.options.isolate,[change.service]:'product:'+this.config.managed_entry_id+':'+change.scope}});break;
          }
          case 'remove': {
            const entry=loader.resolve(change.entry_id);
            // EntryTree.remove(full nested id) in this release forwards that id
            // to the local group store. Use the public owning-tree local id.
            entry.parent.tree.remove(entry.options.id);break;
          }
          case 'enable':await loader.update(change.entry_id,{disabled:false});break;
          case 'retire':await loader.update(change.entry_id,{disabled:true,product_retired:true});break;
          case 'restore':await loader.update(change.entry_id,{disabled:true,product_retired:false});break;
          case 'disable':
            for(const id of (change.cascade?[...preview.disableTargets].reverse():[change.entry_id]))
              await loader.update(id,{disabled:true});
            break;
          case 'reload': {
            const entry=loader.resolve(change.entry_id);if(entry.disabled)fail('disabled_entry_cannot_reload');
            // Disposing a fiber directly makes Loader persist disabled=true.
            // Use the owning Loader lifecycle and restore the exact prior option.
            const disabled=entry.options.disabled===undefined?null:structuredClone(entry.options.disabled);
            let reloadError=null;
            try {
              try {await loader.update(change.entry_id,{disabled:true});}catch(error){reloadError=error;}
              const settled=await Promise.allSettled([...old.map(f=>f.inertia).filter(Boolean),Promise.resolve().then(()=>this.awaitTargets(preview.response.reload))]);
              reloadError??=settled.find(result=>result.status==='rejected')?.reason??null;
            } finally {
              await loader.update(change.entry_id,{disabled});await this.awaitTargets(preview.response.reload);
              await this.verifyPersistence(root.subtree);
            }
            if(reloadError)throw reloadError;
            break;
          }
        }
        await Promise.all(old.map(f=>f.inertia).filter(Boolean));
        if(change.operation==='reload')await this.awaitTargets(preview.response.reload);else await loader.await();
        await this.verifyPersistence(root.subtree);
      } catch(error) {failure=error.code??'configuration_application_failed';}
      const snapshot=this.snapshot();
      if(change.operation==='remove'&&snapshot.nodes.some(node=>node.entry_id===change.entry_id))failure='configuration_change_not_consumed';
      if(['retire','restore'].includes(change.operation)) {
        const node=snapshot.nodes.find(node=>node.entry_id===change.entry_id);
        if(!node||node.retired!==(change.operation==='retire')||node.desired_enabled||node.effective_enabled)
          failure='configuration_change_not_consumed';
      }
      if(change.operation==='move'&&snapshot.nodes.find(node=>node.entry_id===change.entry_id)?.parent_id!==change.parent_id)failure='configuration_change_not_consumed';
      if(change.operation==='reload') {
        const node=snapshot.nodes.find(node=>node.entry_id===change.entry_id);
        const priorId=beforeReload?.registration_id?beforeReload.execution_instance_id:beforeReload?.instance?.instance_id;
        const nextId=node?.registration_id?node.execution_instance_id:node?.instance?.instance_id;
        if(!node?.desired_enabled||!node.effective_enabled||node.instance?.state!=='ACTIVE'||!nextId||nextId===priorId)failure='configuration_change_not_consumed';
      }
      const failed=snapshot.nodes.some(node=>preview.response.reload.includes(node.entry_id)&&node.instance?.state==='FAILED');
      const afterIds=hash([...snapshot.nodes.map(node=>node.entry_id)].sort());
      const changed=beforeFacts!==hash(mutationFacts(snapshot))||beforeIds!==afterIds;
      return {changed,config_revision:snapshot.config_revision,application:failure||failed?'failed':'applied',reason:failure??(failed?'native_initialization_failed':null),snapshot};
    } finally {
      try {if(staged)await executor.preflight({registrations:preview.registrations??[],target_registrations:preview.targetRegistrations,phase:'discard',binding:preview.binding,candidates:{}});}
      finally {release();}
    }
  }
  async verifyOwnedStorage(tree) {
    if(typeof this.config.storage_root!=='string')fail('owned_storage_root_required');
    const directory=await realpath(this.config.storage_root), filename=await realpath(tree.filename);
    if(!filename.startsWith(directory+path.sep)||!filename.endsWith('.json'))fail('configuration_outside_owned_storage');
    return filename;
  }
  async verifyPersistence(tree) {
    // Include.write schedules I/O. Verify disk through the public filename,
    // never call its private flushWrite or report a queued save as persisted.
    const filename=await this.verifyOwnedStorage(tree);
    const expected=JSON.parse(JSON.stringify(tree.root.data));
    for(let attempt=0;attempt<100;attempt++) {
      try {if(isDeepStrictEqual(JSON.parse(await readFile(filename,'utf8')),expected))return;}
      catch(error){if(!(error instanceof SyntaxError))throw error;}
      await delay(20);
    }
    fail('configuration_persistence_unverified');
  }
}
export function apply(ctx,config) {
  const governance=new CordisGovernance(ctx,config);
  ctx.provide('productCordisGovernance',governance);
}
