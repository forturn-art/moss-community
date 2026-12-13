import {parseMessageDescriptor} from '../../../../packages/dsh-ui/messages.mjs';
const HEX=/^[a-f0-9]{64}$/,OWNER=/^[a-z][a-z0-9_-]{0,63}$/;
const RESERVED=new Set(['common','platform','app','constructor','prototype','__proto__']);
const own=(value,key)=>value!==null&&typeof value==='object'&&Object.hasOwn(value,key);

/** Pure render-time display projection. Identity is captured with the original
 * authorized DTO read, owner comes from its trusted catalog, never metadata.
 * Nested schema nodes require the root publication generation explicitly.
 * No mutation, recursive schema walk, request, registration or execution. */
export function createPresentationMessages({client,getNamespaceGeneration,readIdentity}){
 function current(dto,context={}){
  const {owner,identity,generation}=context;
  if(typeof identity!=='string'||!identity||identity!==readIdentity()
   ||typeof owner!=='string'||!OWNER.test(owner)||RESERVED.has(owner))return null;
  const adopted=own(context,'generation')?generation:own(dto,'presentation_generation')?dto.presentation_generation:undefined;
  if(typeof adopted!=='string'||!HEX.test(adopted))return null;
  try{
   if(getNamespaceGeneration(owner)!==adopted||readIdentity()!==identity)return null;
  }catch{return null;}
  return owner;
 }
 function translate(original,value,owner){
  if(typeof original!=='string')return original;
  const descriptor=parseMessageDescriptor(value,{expectedNamespace:owner});
  if(!descriptor||descriptor.fallback!==original)return original;
  try{
   if(!client.hasTranslation(owner,descriptor.key,descriptor.params))return original;
   const text=client.t(owner,descriptor.key,descriptor.params,original);return typeof text==='string'?text:original;
  }
  catch{return original;}
 }
 return Object.freeze({
  text(dto,field,context){
   const original=own(dto,field)?dto[field]:undefined;
   const owner=current(dto,context);
   return owner&&own(dto,field+'_descriptor')?translate(original,dto[field+'_descriptor'],owner):original;
  },
  texts(dto,field,context){
   const original=own(dto,field)?dto[field]:undefined,owner=current(dto,context);
   if(!owner||!Array.isArray(original)||!own(dto,field+'_descriptors'))return original;
   const descriptors=dto[field+'_descriptors'];
   if(!Array.isArray(descriptors)||descriptors.length!==original.length)return original;
   return original.map((value,index)=>translate(value,descriptors[index],owner));
  },
  enumLabel(schema,value,context){
   const key=String(value),labels=schema?.enumLabels;
   const original=own(labels,key)&&typeof labels[key]==='string'&&labels[key]?labels[key]:key;
   const owner=own(context,'generation')?current(schema,context):null,values=schema?.enum,descriptors=schema?.enumLabelDescriptors;
   if(!owner||!Array.isArray(values)||!own(labels,key)||!own(descriptors,key))return original;
   // A finite, single-level declaration only. Never infer complex-value keys or
   // choose between collisions such as 1/'1', true/'true', null/'null', or 0/-0.
   const keys=new Set();let included=false;
   for(const choice of values){
    if(choice!==null&&typeof choice!=='string'&&typeof choice!=='boolean'&&!(typeof choice==='number'&&Number.isSafeInteger(choice)))return original;
    const candidate=String(choice);if(keys.has(candidate))return original;
    keys.add(candidate);if(Object.is(choice,value)||choice===value)included=true;
   }
   return included?translate(original,descriptors[key],owner):original;
  },
 });
}
