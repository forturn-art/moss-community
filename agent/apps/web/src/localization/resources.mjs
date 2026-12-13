/** Host-owned publication loader. Plugins never receive registration or fetch authority. */
import {SUPPORTED_LOCALES} from './index.mjs';
const BASE='zh-Hans',MAX_BYTES=262144,MAX_NAMESPACES=64;
const HEX=/^[a-f0-9]{64}$/,OWNER=/^[a-z][a-z0-9_-]{0,63}$/;
const PATH=/^[A-Za-z0-9_-][A-Za-z0-9_.-]*(?:\/[A-Za-z0-9_-][A-Za-z0-9_.-]*)*\.json$/;
const RESERVED=new Set(['common','platform','app','constructor','prototype','__proto__']);
const plain=v=>v!==null&&typeof v==='object'&&!Array.isArray(v)&&[Object.prototype,null].includes(Object.getPrototypeOf(v));
const keys=(value,names)=>plain(value)&&Object.keys(value).sort().join(',')===[...names].sort().join(',');
const failure=()=>Error('locale_resource_unavailable');
const aborted=()=>new DOMException('Locale publication has expired','AbortError');
const noop=()=>{};
function publication(pluginId,ui){
 if(!ui?.localization)return null;
 const index=ui.localization;
 if(!OWNER.test(pluginId)||RESERVED.has(pluginId)||!HEX.test(ui.asset_revision||'')
   ||!keys(index,['schema_version','namespace','base_locale','generation','locales'])
   ||index.schema_version!==1||index.namespace!==pluginId||index.base_locale!==BASE||!HEX.test(index.generation||'')
   ||!plain(index.locales)||!Object.hasOwn(index.locales,BASE)||Object.keys(index.locales).length>11)throw failure();
 const locales={};
 for(const locale of Object.keys(index.locales).sort()){
  const row=index.locales[locale];
  if(!SUPPORTED_LOCALES.includes(locale)||!keys(row,['asset','sha256','resource_version'])||typeof row.asset!=='string'
    ||row.asset.length>240||!PATH.test(row.asset)||row.asset.split('/').some(p=>['.','..','src','tests','node_modules','vendor','__pycache__'].includes(p))
    ||!HEX.test(row.sha256||'')||typeof row.resource_version!=='string'||!row.resource_version||row.resource_version.length>256)throw failure();
  locales[locale]=Object.freeze({...row});
 }
 const descriptor=Object.freeze({pluginId,namespace:pluginId,generation:index.generation,revision:ui.asset_revision,locales:Object.freeze(locales)});
 return {...descriptor,signature:JSON.stringify(descriptor)};
}
function withAbort(promise,signal){
 if(signal.aborted)return Promise.reject(aborted());
 return new Promise((resolve,reject)=>{
  const stop=()=>{signal.removeEventListener('abort',stop);reject(aborted())};signal.addEventListener('abort',stop,{once:true});
  Promise.resolve(promise).then(value=>{signal.removeEventListener('abort',stop);signal.aborted?reject(aborted()):resolve(value)},error=>{signal.removeEventListener('abort',stop);reject(error)});
 });
}
async function readBounded(response,signal){
 const length=response.headers?.get('content-length');
 if(!response.ok||length&&(!/^\d+$/.test(length)||Number(length)>MAX_BYTES)||!response.body?.getReader)throw failure();
 const reader=response.body.getReader(),parts=[];let total=0;
 try{
  while(true){const {done,value}=await withAbort(reader.read(),signal);if(done)break;total+=value.byteLength;if(total>MAX_BYTES)throw failure();parts.push(value);}
 }catch(error){void reader.cancel().catch(noop);throw error}finally{reader.releaseLock()}
 if(!total)throw failure();const bytes=new Uint8Array(total);let offset=0;for(const part of parts){bytes.set(part,offset);offset+=part.byteLength}return bytes;
}
async function sha256(bytes){
 if(!globalThis.crypto?.subtle)throw failure();
 return Array.from(new Uint8Array(await globalThis.crypto.subtle.digest('SHA-256',bytes)),v=>v.toString(16).padStart(2,'0')).join('');
}

export function createLocaleResourceLoader({client,fetch:fetcher,readIdentity,eventTarget,document,digest=sha256}){
 if(!client||![fetcher,readIdentity,digest].every(v=>typeof v==='function'))throw failure();
 const entries=new Map(),leases=new Set();let owner=readIdentity(),stop=null;
 function retire(entry){
  if(!entry||entry.retired)return;entry.retired=true;entry.controller.abort();
  for(const lease of entry.leases)if(lease.entry===entry)lease.entry=null;entry.leases.clear();
  if(entries.get(entry.namespace)===entry){entries.delete(entry.namespace);client.setNamespaceGeneration(entry.namespace,null)}
 }
 function detach(lease){
  const entry=lease.entry;lease.entry=null;if(!entry)return;entry.leases.delete(lease);
  if(!entry.leases.size)retire(entry);
 }
 function close(lease){if(lease.closed)return;lease.closed=true;leases.delete(lease);lease.signal.removeEventListener('abort',lease.onAbort);lease.observationController?.abort();detach(lease)}
 function syncOwner(){const next=readIdentity();if(next!==owner){owner=next;for(const lease of [...leases])close(lease)}}
 function checkLease(lease){syncOwner();if(lease.closed||lease.signal.aborted||lease.owner!==owner)throw aborted();lease.ensureCurrent()}
 function checkEntry(entry){syncOwner();if(entry.retired||entry.owner!==owner||entries.get(entry.namespace)!==entry)throw aborted()}
 function bind(lease,descriptor){
  checkLease(lease);if(!descriptor){detach(lease);return null}
  let entry=entries.get(descriptor.namespace);
  if(entry?.signature!==descriptor.signature){
   if(entry)retire(entry);if(entries.size>=MAX_NAMESPACES)throw failure();
   entry={...descriptor,instance:Symbol('locale-publication-instance'),owner,controller:new AbortController(),leases:new Set(),pending:new Map(),loaded:new Set(),retired:false};
   entries.set(entry.namespace,entry);
  }
  if(lease.entry!==entry){detach(lease);entry.leases.add(lease);lease.entry=entry}
  client.setNamespaceGeneration(entry.namespace,entry.generation);return entry;
 }
 function load(entry,locale){
  checkEntry(entry);if(entry.loaded.has(locale))return Promise.resolve();if(entry.pending.has(locale))return entry.pending.get(locale);
  const row=entry.locales[locale];if(!row)return Promise.resolve();
  const task=(async()=>{
   const signal=AbortSignal.any([entry.controller.signal,AbortSignal.timeout(10_000)]);
   const asset=row.asset.split('/').map(encodeURIComponent).join('/');
   const url='/api/v1/hosted-plugins/'+encodeURIComponent(entry.pluginId)+'/asset-bundles/'+entry.revision+'/'+asset+'?locale_generation='+entry.generation;
   const response=await withAbort(fetcher(url,{signal,cache:'no-store',redirect:'error',credentials:'same-origin'}),signal);checkEntry(entry);
   if(response.headers?.get('content-type')?.split(';')[0].trim()!=='application/json')throw failure();
   const bytes=await readBounded(response,signal);checkEntry(entry);
   if(await withAbort(digest(bytes),signal)!==row.sha256)throw failure();checkEntry(entry);
   const value=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(bytes));
   if(value.locale!==locale||value.resource_version!==row.resource_version)throw failure();
   // The core validates namespace, plaintext templates and Chinese parameter parity.
   if(!client.registerBundle(entry.namespace,entry.generation,value))throw aborted();entry.loaded.add(locale);
  })();
  entry.pending.set(locale,task);task.then(()=>entry.pending.delete(locale),()=>entry.pending.delete(locale));return task;
 }
 async function ensure(entry){
  if(!entry)return;await load(entry,BASE);checkEntry(entry);
  const locale=client.getLocale().effective_locale;if(locale!==BASE&&entry.locales[locale])await load(entry,locale);
 }
 async function revalidate(lease){
  if(lease.closed||lease.revalidating)return;lease.revalidating=true;
  const before=lease.entry,globalBefore=entries.get(lease.pluginId),observation=lease.observation;
  const controller=new AbortController();lease.observationController=controller;
  try{
   checkLease(lease);const signal=AbortSignal.any([lease.signal,controller.signal,AbortSignal.timeout(10_000)]);
   const ui=await withAbort(lease.revalidate({signal}),signal);checkLease(lease);
   if(lease.observation!==observation||lease.entry!==before||entries.get(lease.pluginId)!==globalBefore)return;
   await withAbort(ensure(bind(lease,publication(lease.pluginId,ui))),signal);
  }catch{
   if(!lease.closed&&lease.observation===observation&&lease.entry===before&&entries.get(lease.pluginId)===globalBefore)retire(before);
  }finally{
   if(lease.observationController===controller)lease.observationController=null;
   lease.revalidating=false;
   if(lease.pendingRevalidation&&!lease.closed){lease.pendingRevalidation=false;void revalidate(lease)}
  }
 }
 function requestRevalidation(lease){
  if(lease.closed)return;lease.observation++;
  if(lease.revalidating){lease.pendingRevalidation=true;lease.observationController?.abort();return}
  void revalidate(lease);
 }
 const localeChanged=()=>{syncOwner();for(const entry of entries.values())void ensure(entry).catch(noop)};
 const refresh=event=>{syncOwner();for(const lease of [...leases])if(!event?.detail||event.detail===lease.pluginId)requestRevalidation(lease)};
 const visible=()=>{if(document.visibilityState==='visible')refresh()};
 const storage=event=>{if(event.key===null||['dsh_token','dsh_account'].includes(event.key))syncOwner()};
 return Object.freeze({
  // Render may precede React effects/storage events. Close the old identity's
  // leases synchronously before exposing the adopted generation.
  getNamespaceGeneration(namespace){syncOwner();return entries.has(namespace)?client.getNamespaceGeneration(namespace):null;},
  // Host-only lifetime proof. Identical publication bytes never revive an old entry.
  getNamespaceInstance(namespace){syncOwner();return entries.get(namespace)?.instance??null;},
  captureResourceInstances(){syncOwner();return new Map([...entries].map(([namespace,entry])=>[namespace,entry.instance]));},
  start(){
   if(stop)throw Error('locale_resources_already_started');const unsubscribe=client.subscribeLocale(localeChanged);
   eventTarget.addEventListener('focus',refresh);eventTarget.addEventListener('dsh:plugin-state-changed',refresh);eventTarget.addEventListener('storage',storage);document.addEventListener('visibilitychange',visible);
   let closed=false;stop=()=>{if(closed)return;closed=true;unsubscribe();eventTarget.removeEventListener('focus',refresh);eventTarget.removeEventListener('dsh:plugin-state-changed',refresh);eventTarget.removeEventListener('storage',storage);document.removeEventListener('visibilitychange',visible);for(const lease of [...leases])close(lease);stop=null};return stop;
  },
  async acquire({pluginId,ui,signal,ensureCurrent,revalidate:readPublication}){
   syncOwner();let descriptor=publication(pluginId,ui);if(!descriptor)return Object.freeze({destroy:noop});
   if(!signal||signal.aborted||typeof signal.addEventListener!=='function'||typeof ensureCurrent!=='function'||typeof readPublication!=='function')throw aborted();
   const lease={pluginId,owner,signal,ensureCurrent,revalidate:readPublication,entry:null,closed:false,revalidating:false,observation:0,observationController:null,pendingRevalidation:false,onAbort:null};
   lease.onAbort=()=>close(lease);leases.add(lease);signal.addEventListener('abort',lease.onAbort,{once:true});
   // A delayed initial identity may predate a publication another surface has
   // already adopted. Observe current authority before replacing that live entry.
   const observed=entries.get(descriptor.namespace);
   if(observed&&observed.signature!==descriptor.signature){
    const observation=lease.observation;
    const readSignal=AbortSignal.any([signal,AbortSignal.timeout(10_000)]);
    const fresh=await withAbort(lease.revalidate({signal:readSignal}),readSignal);checkLease(lease);
    if(lease.observation!==observation)throw aborted();
    descriptor=publication(pluginId,fresh);
    const current=entries.get(pluginId);
    if(current!==observed&&current?.signature!==descriptor?.signature)throw aborted();
    if(!descriptor&&current===observed)retire(observed);
   }
   // Initial resource failure keeps this lifetime-bound lease for safe recovery.
   await withAbort(ensure(bind(lease,descriptor)),signal);checkLease(lease);return Object.freeze({destroy(){close(lease)}});
  },
 });
}
