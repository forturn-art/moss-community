/** Display metadata only. Business results, identity, translation and HTTP semantics stay with callers. */
export function parseMessageDescriptor(value,{expectedNamespace}={}) {
 const plain=v=>v!==null&&typeof v==='object'&&Object.getPrototypeOf(v)===Object.prototype;
 const unsafe=new Set(['__proto__','constructor','prototype']);
 const text=(v,max)=>typeof v==='string'&&Array.from(v).length<=max&&!/\u0000|[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/u.test(v);
 if(!plain(value)||Object.keys(value).sort().join(',')!=='fallback,key,namespace,params')return null;
 const {namespace,key,params,fallback}=value;
 if(typeof namespace!=='string'||! /^[a-z][a-z0-9_.-]{0,63}$/.test(namespace)||unsafe.has(namespace)||expectedNamespace!==undefined&&namespace!==expectedNamespace
  ||typeof key!=='string'||! /^[A-Za-z][A-Za-z0-9_.-]{0,127}$/.test(key)||unsafe.has(key)
  ||!plain(params)||Object.keys(params).length>64||!text(fallback,16384)||!fallback.trim()||/<\/?[A-Za-z][^>]*>|\$t\(|{{\s*-/.test(fallback))return null;
 const placeholder=/{{\s*([A-Za-z][A-Za-z0-9_]*)\s*}}/g;
 if(fallback.replace(placeholder,'').includes('{{'))return null;
 for(const match of fallback.matchAll(placeholder))if(!Object.hasOwn(params,match[1]))return null;
 let bytes=0;const copied={},encoder=new TextEncoder();
 for(const [name,item]of Object.entries(params)){
  if(! /^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(name)||unsafe.has(name)||!(text(item,8192)||typeof item==='number'&&Number.isFinite(item)))return null;
  bytes+=encoder.encode(name).length+encoder.encode(String(item)).length;if(bytes>32768)return null;
  copied[name]=item;
 }
 return Object.freeze({namespace,key,params:Object.freeze(copied),fallback});
}

export function attachMessageDescriptor(error,envelope,options={}) {
 if(!envelope||typeof envelope!=='object'||Array.isArray(envelope))return error;
 const layers=[envelope,envelope.detail,envelope.error].filter(value=>value&&typeof value==='object'&&!Array.isArray(value));
 for(const layer of layers){
  if(error.serverCode===undefined&&typeof layer.code==='string'&&/^[A-Za-z][A-Za-z0-9_.:-]{0,127}$/.test(layer.code)){
   error.serverCode=layer.code;if(error.code===undefined)error.code=layer.code;
  }
  if(error.message_descriptor===undefined){const descriptor=parseMessageDescriptor(layer.message_descriptor,options);if(descriptor)error.message_descriptor=descriptor;}
 }
 return error;
}

/** Call at render/binding time so existing errors follow later language changes. Never returns HTML. */
export function resolveMessage(localization,value,fallback) {
 if(typeof value==='function')return resolveMessage(localization,value(),fallback);
 if(typeof value==='number')return String(value);
 const descriptor=parseMessageDescriptor(value?.message_descriptor??value);
 if(!descriptor)return fallback??(typeof value?.message==='string'?value.message:typeof value==='string'?value:'');
 const source=localization?.t?localization:undefined;
 return source?source.t(descriptor.namespace,descriptor.key,descriptor.params,descriptor.fallback)
  :descriptor.fallback.replace(/{{\s*([A-Za-z][A-Za-z0-9_]*)\s*}}/g,(_,name)=>String(descriptor.params[name]));
}

/** Bounded JSON error bodies only. HTML/proxy text never becomes a user-facing server message. */
export async function readErrorBody(response,{ensureCurrent=()=>{},signal,limit=262144}={}) {
 const check=()=>{ensureCurrent();if(signal?.aborted)throw new DOMException('Request aborted','AbortError');};
 check();
 const type=(response.headers?.get?.('content-type')||'').split(';')[0].trim().toLowerCase();
 if(!(type==='application/json'||type.endsWith('+json'))||!response.body?.getReader||!Number.isSafeInteger(limit)||limit<1)return null;
 const reader=response.body.getReader(),chunks=[];let length=0,complete=false;
 const cancel=()=>{void reader.cancel().catch(()=>{});};
 signal?.addEventListener('abort',cancel,{once:true});
 try{
  while(true){
   check();let next;try{next=await reader.read();}catch{check();return null;}
   check();const {done,value}=next;if(done){complete=true;break;}
   length+=value.byteLength;if(length>limit){await reader.cancel();return null;}chunks.push(value);
  }
  const bytes=new Uint8Array(length);let offset=0;for(const chunk of chunks){bytes.set(chunk,offset);offset+=chunk.byteLength;}
  let result;try{result=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(bytes));}catch{return null;}
  check();return result&&typeof result==='object'&&!Array.isArray(result)?result:null;
 }finally{signal?.removeEventListener('abort',cancel);if(!complete)cancel();reader.releaseLock();}
}

/** Explicit text/attribute slots only. Never scans DOM, sets HTML or rebuilds controls. */
export function createTextBindings({namespace,messages,localization,document:doc=globalThis.document}) {
 if(!parseMessageDescriptor({namespace,key:'base',params:{},fallback:'base'})||!messages||typeof messages!=='object'||Array.isArray(messages))throw Error('invalid_ui_message_source');
 const base=Object.freeze({...messages}),records=new Set();let bound=new WeakMap(),closed=false;
 const resolve=value=>typeof value==='function'?resolve(value()):value==null?'':resolveMessage(localization,value,typeof value==='string'||typeof value==='number'?String(value):undefined);
 const parameter=value=>typeof value==='function'?parameter(value()):typeof value==='number'?value:resolve(value);
 const t=(key,params={})=>{
  if(!Object.hasOwn(base,key)||typeof base[key]!=='string')throw Error('unknown_ui_message');
  const values=Object.fromEntries(Object.entries(params).map(([name,value])=>[name,parameter(value)]));
  try{const translated=localization?.t?.(namespace,key,values,base[key]);if(typeof translated==='string')return translated;}catch{/* Identity teardown cannot turn a label into a failed business operation. */}
  return base[key].replace(/{{\s*([A-Za-z][A-Za-z0-9_]*)\s*}}/g,(token,name)=>Object.hasOwn(values,name)?String(values[name]):token);
 };
 const write=(node,entry)=>{const value=resolve(entry.value);if(entry.type==='text')entry.target.data=value;else node.setAttribute(entry.name,value);};
 const bind=(node,kind,value,name)=>{
  let slots=bound.get(node);if(!slots){slots=new Map();bound.set(node,slots);}
  let entry=slots.get(kind);
  if(entry){records.delete(entry.record);}
  const target=name?undefined:entry?.target?.parentNode===node?entry.target:doc.createTextNode('');
  if(target&&target.parentNode!==node)node.appendChild(target);
  const record={node:new WeakRef(node),kind};entry={record,type:name?'attribute':'text',name,target,value};slots.set(kind,entry);write(node,entry);
  if(!closed)records.add(record);
  return node;
 };
 const unsubscribe=localization?.subscribeLocale?.(()=>{
  if(closed)return;
  for(const record of records){
   const node=record.node.deref(),slots=node&&bound.get(node),entry=slots?.get(record.kind);
   if(!node||!entry||entry.record!==record){records.delete(record);continue;}
   if(entry.type==='text'&&entry.target.parentNode!==node){records.delete(record);slots.delete(record.kind);continue;}
   write(node,entry);
  }
 });
 const descriptor=(key,params={})=>{
  if(!Object.hasOwn(base,key))throw Error('unknown_ui_message');
  const value=parseMessageDescriptor({namespace,key,params:Object.fromEntries(Object.entries(params).map(([name,value])=>[name,parameter(value)])),fallback:base[key]});
  if(!value)throw Error('invalid_ui_message_descriptor');return value;
 };
 return {t,resolve,message:(key,params={})=>()=>t(key,params),descriptor,error:(key,params={})=>attachMessageDescriptor(new Error(base[key]),{message_descriptor:descriptor(key,params)}),text:(node,value)=>bind(node,'text',value),
  attribute:(node,name,value)=>bind(node,'attribute:'+name,value,name),
  destroy(){if(closed)return;closed=true;unsubscribe?.();records.clear();bound=new WeakMap();}};
}
