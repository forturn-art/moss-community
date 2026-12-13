import {parseMessageDescriptor} from '../../../../packages/dsh-ui/messages.mjs';
import {createPresentationMessages} from './presentation-metadata.mjs';

const data=(object,key)=>{
 if(object===null||typeof object!=='object')return undefined;
 const descriptor=Object.getOwnPropertyDescriptor(object,key);
 return descriptor&&Object.hasOwn(descriptor,'value')?descriptor.value:undefined;
};
const plain=value=>value!==null&&typeof value==='object'&&!Array.isArray(value)&&[Object.prototype,null].includes(Object.getPrototypeOf(value));
function descriptorSnapshot(value,owner){
 if(!plain(value))return null;
 const copy={};
 for(const key of Object.keys(value)){
  const field=Object.getOwnPropertyDescriptor(value,key);if(!field||!Object.hasOwn(field,'value'))return null;
  if(key==='params'){
   if(!plain(field.value))return null;
   const pairs=[];
   for(const name of Object.keys(field.value).sort()){
    const param=Object.getOwnPropertyDescriptor(field.value,name);
    if(!param||!Object.hasOwn(param,'value'))return null;pairs.push([name,param.value]);
   }
   copy.params=Object.fromEntries(pairs);
  }else Object.defineProperty(copy,key,{value:field.value,enumerable:true});
 }
 return parseMessageDescriptor(copy,{expectedNamespace:owner});
}
function snapshot(slot){
 const owner=data(slot,'plugin_id'),type=data(slot,'type'),view=data(slot,'view'),title=data(slot,'title'),generation=data(slot,'presentation_generation');
 if(typeof owner!=='string'||typeof title!=='string'||!['header','required','summary','optional'].includes(type)
  ||typeof view!=='string'||! /^[A-Za-z_$][\w$]*$/.test(view))return null;
 const descriptor=descriptorSnapshot(data(slot,'title_descriptor'),owner);
 if(!descriptor||descriptor.fallback!==title)return null;
 const proof=JSON.stringify([owner,type,view,title,generation,descriptor]);
 return {owner,type,view,title,generation,descriptor,proof};
}

/** Host-only observation. Plugins receive facade.text, never begin/observe or loader credentials. */
export function createAuthorizedSlotPresentation({client,readIdentity,getNamespaceGeneration,getNamespaceInstance,captureResourceInstances,accountId,tenantId,ensureCurrent,signal}){
 const identity=readIdentity(),records=new WeakMap(),tickets=new WeakMap();let sequence=0,dead=false;
 const messages=createPresentationMessages({client,readIdentity,getNamespaceGeneration});
 const invalidate=()=>{dead=true;sequence++};
 signal.addEventListener('abort',invalidate,{once:true});
 function current(){
  if(dead||signal.aborted)return false;
  try{ensureCurrent();if(!identity||readIdentity()!==identity){invalidate();return false}return true}
  catch{invalidate();return false}
 }
 const facade=Object.freeze({text(dto,field){
  let record;
  try{
   if(field!=='title')return '';
   record=dto&&typeof dto==='object'?records.get(dto):undefined;
   if(!record)return typeof data(dto,'title')==='string'?data(dto,'title'):'';
   if(!current()||record.sequence!==sequence||!record.snapshot||!record.instance)return record.title;
   const live=snapshot(dto),saved=record.snapshot;
   if(!live||live.proof!==saved.proof||getNamespaceInstance(saved.owner)!==record.instance)return record.title;
   // Resolve the private immutable copy; the business DTO is never frozen or rewritten.
   return messages.text({title:saved.title,title_descriptor:saved.descriptor},'title',{owner:saved.owner,identity,generation:saved.generation});
  }catch{return record?.title??''}
 }});
 return Object.freeze({facade,
  begin(){
   sequence++;if(!current())return null;
   const ticket=Object.freeze({});tickets.set(ticket,{sequence,instances:captureResourceInstances()});return ticket;
  },
  observe(body,ticket){
   const captured=ticket&&tickets.get(ticket);
   try{
   if(!current()||!captured||captured.sequence!==sequence||data(body,'account_id')!==accountId||data(body,'tenant_id')!==tenantId)return;
   const slots=data(body,'slots');if(!Array.isArray(slots))return;
   const counts=new Map();
   for(const slot of slots){const key=JSON.stringify([data(slot,'plugin_id'),data(slot,'type'),data(slot,'view')]);counts.set(key,(counts.get(key)||0)+1)}
   for(const slot of slots){
    const title=data(slot,'title');if(typeof title!=='string')continue;
    let value;try{value=snapshot(slot)}catch{value=null}
    const key=JSON.stringify([data(slot,'plugin_id'),data(slot,'type'),data(slot,'view')]);
    const instance=value&&counts.get(key)===1?captured.instances.get(value.owner):null;
    const trusted=value&&instance&&getNamespaceInstance(value.owner)===instance?value:null;
    records.set(slot,{sequence,title,snapshot:trusted,instance:trusted?instance:null});
   }
   }catch{if(captured?.sequence===sequence)sequence++}
  },
 });
}

/** Wrap only the SDK's successful declared JSON result, preserving its checks and object. */
export function observeSlotResponses(http,presentation){
 return {...http,async request(path,options={}){
  const eligible=(path==='/me/workbench-slots'||path==='/api/v1/me/workbench-slots')&&String(options?.method||'GET').toUpperCase()==='GET';
  let ticket=null;
  if(eligible)try{ticket=presentation.begin()}catch{/* Display proof must never prevent dispatch. */}
  const result=await http.request(path,options);
  if(eligible)try{presentation.observe(result,ticket)}catch{/* Preserve the SDK's successful original result. */}
  return result;
 }};
}
