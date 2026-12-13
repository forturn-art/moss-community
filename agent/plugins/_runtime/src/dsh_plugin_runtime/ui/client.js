// BEGIN GENERATED PUBLIC MESSAGE HELPERS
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
// END GENERATED PUBLIC MESSAGE HELPERS

// SDK construction provenance only. The optional display attachment never changes failure semantics.
const sdkErrorMessages=new WeakMap();
function sdkOwnedError(error,key,params={},fallback){
 try{
  if(error.message_descriptor!==undefined)return error;
  const message=error.message;
  sdkErrorMessages.set(error,{message,descriptor:undefined});
  const descriptor=parseMessageDescriptor({namespace:'platform.hosted',key,params:typeof params==='function'?params(error):params,fallback:fallback??message});
  if(!descriptor)return error;
  Object.defineProperty(error,'message_descriptor',{value:descriptor,writable:true,configurable:true,enumerable:false});
  if(error.message_descriptor===descriptor)sdkErrorMessages.set(error,{message,descriptor});
 }catch{/* Keep the actual original Error/DOMException even if optional metadata fails. */}
 return error;
}
/** Read-only proof from this exact public SDK module. No identity, registration or request authority. */
export function getSdkErrorMessage(error){
 let own;try{own=sdkErrorMessages.get(error)}catch{return undefined}
 if(!own)return undefined;
 try{return own.descriptor&&error.message===own.message&&error.message_descriptor===own.descriptor?own.descriptor:null;}catch{return null;}
}
function sdkUploadStateError(receipt){
 const message=receipt.state==='expired'?'上传暂存已过期，请重新上传':'上传记录无法继续：'+receipt.state;
 const error=Error(message);
 return message==='上传暂存已过期，请重新上传'?sdkOwnedError(error,'sdk.uploadExpired'):sdkOwnedError(error,'sdk.uploadState',{state:message.slice('上传记录无法继续：'.length)},'上传记录无法继续：{{state}}');
}
// Optional upload transport shared by embedded and companion hosts. Ordinary requests keep fetch.
export function uploadRequest(url,options={}) {
 return new Promise((resolve,reject)=>{
  const {signal,onUploadProgress}=options;
  if(signal?.aborted){reject(sdkOwnedError(new DOMException('上传已取消','AbortError'),'sdk.uploadCancelled'));return;}
  const xhr=new XMLHttpRequest();let settled=false;
  const finish=(error,value)=>{if(settled)return;settled=true;signal?.removeEventListener('abort',abort);error?reject(error):resolve(value);};
  const abort=()=>{xhr.abort();finish(sdkOwnedError(new DOMException('上传已取消','AbortError'),'sdk.uploadCancelled'));};
  xhr.open(options.method||'POST',url);xhr.timeout=600000;
  new Headers(options.headers).forEach((v,k)=>xhr.setRequestHeader(k,v));
  xhr.upload.onprogress=e=>{if(!settled&&!signal?.aborted&&e.lengthComputable)onUploadProgress?.({loaded:e.loaded,total:e.total});};
  xhr.onload=()=>{try{finish(null,new Response(xhr.responseText,{status:xhr.status}));}catch(error){finish(error);}};
  xhr.onerror=()=>finish(sdkOwnedError(Error('上传网络中断，请核对个人空间后重试'),'sdk.uploadNetwork'));
  xhr.ontimeout=()=>finish(sdkOwnedError(Error('上传超时，请核对个人空间后重试'),'sdk.uploadTimeout'));
  xhr.onabort=()=>finish(sdkOwnedError(new DOMException('上传已取消','AbortError'),'sdk.uploadCancelled'));
  signal?.addEventListener('abort',abort,{once:true});
  if(signal?.aborted){abort();return;}
  try{xhr.send(options.body);}catch(error){finish(error);}
 });
}
// Public, identity-bound platform adapter used by embedded and companion UIs.
function createProfessionalClientFactory({pluginId, resourceId, identity, request, call, downloadFile, authorization, lifecycleSignal, cancelCall, httpTransport, httpRoutes, fetchResponse, ensureCurrent, fileBlob, usageKind="business"}) {
 if(!httpTransport&&typeof fetchResponse==='function')httpTransport=createDeclaredUiHttp({routes:httpRoutes,fetchResponse,signal:lifecycleSignal,ensureCurrent});
 if(!['business','test'].includes(usageKind))throw sdkOwnedError(Error('调用分类无效'),'sdk.usageInvalid');
 if(resourceId!==undefined&&(typeof resourceId!=='string'||!resourceId.trim()))throw sdkOwnedError(Error('资源标识无效'),'sdk.resourceInvalid');
 const id=encodeURIComponent(pluginId), query=tenant=>tenant?'?tenant_id='+encodeURIComponent(tenant):'';
 const administrator=(identity.permissions||[]).some(p=>p==='platform:admin'||p==='tenant:admin');
 const context=()=>request('/hosted-plugins/'+id+'/context');
 const invoke=async(operation,payload,options={})=>{
  const kind=options.usageKind??usageKind;
  if(!['business','test'].includes(kind))throw sdkOwnedError(Error('调用分类无效'),'sdk.usageInvalid');
  const readOnly=options.readOnly===true;
  const cancelled=()=>sdkOwnedError(new DOMException('调用已取消或页面已离开','AbortError'),'sdk.callCancelledOrLeft');
  if(lifecycleSignal?.aborted||options.signal?.aborted)throw cancelled();
  const signals=[...(readOnly?[]:[lifecycleSignal]),options.signal].filter(Boolean);
  const signal=signals.length?AbortSignal.any(signals):undefined;
  const stale=()=>readOnly&&lifecycleSignal?.aborted;
  if(resourceId!==undefined){
   // This abort only stops HTTP waiting; resource target cancellation is not yet supported.
   const waitingStopped=()=>Object.assign(sdkOwnedError(new Error('已停止等待；后台处理是否结束尚未确认。'),'sdk.waitStopped'),{name:'ResourceWaitStoppedError'});
   let record;
   try{record=await request('/resources/'+encodeURIComponent(resourceId)+'/'+operation,{method:'POST',headers:{'Content-Type':'application/json','X-DSH-Expected-Plugin':pluginId,...(kind==='test'?{'X-DSH-Usage-Kind':'test'}:{})},body:JSON.stringify({input:payload,confirm:options.confirm===true}),signal,readOnly,redirect:'error'});}
   catch(error){if(signal?.aborted)throw waitingStopped();if(stale())throw cancelled();throw error;}
   if(signal?.aborted)throw waitingStopped();
   if(stale())throw cancelled();
   if(record?.resource_id!==resourceId||record?.output?.plugin!==pluginId||!Number.isInteger(record?.version_no)||record.version_no<1)throw sdkOwnedError(Error('资源执行来源不匹配'),'sdk.executionSource');
   if(kind==='test'&&record.output.usage_kind!=='test')throw sdkOwnedError(Error('执行已返回，但测试分类未确认；请核对结果，不要重复执行。'),'sdk.testUnconfirmed');
   const {result,items,total,meta,code}=record.output;
   const message_descriptor=parseMessageDescriptor(record.output.message_descriptor,{expectedNamespace:pluginId});
   return {ok:true,...(result!==undefined?{result}:{}),...(items!==undefined?{items}:{}),...(total!==undefined?{total}:{}),...(meta!==undefined?{meta}:{}),...(typeof code==='string'?{code}:{}),...(message_descriptor?{message_descriptor}:{}),source:{resource_id:record.resource_id,version_no:record.version_no}};
  }
  const classified={...options,...(kind==='test'?{usageKind:'test'}:{}),...(typeof options.onEvent==='function'?{onEvent:event=>{if(signal?.aborted||stale()||lifecycleSignal?.aborted)throw cancelled();options.onEvent(event);}}:{})};
  if(typeof cancelCall!=='function'){
   try{const result=await call(operation,payload,{...classified,signal});if(signal?.aborted||stale())throw cancelled();return result;}
   catch(error){if(signal?.aborted||stale())throw cancelled();throw error;}
  }
  // getRandomValues also works on LAN HTTP; keep the 128-bit cancellation ID contract.
  const requestId=Array.from(crypto.getRandomValues(new Uint8Array(16)),byte=>byte.toString(16).padStart(2,'0')).join('');
  let sent=false;
  const cancel=()=>{if(!sent){sent=true;try{Promise.resolve(cancelCall(requestId)).catch(()=>{});}catch{/* cancellation remains best effort; audit proves stop */}}};
  signal?.addEventListener('abort',cancel,{once:true});
  try{
   const result=await call(operation,payload,{...classified,signal,requestId});
   if(signal?.aborted||stale())throw cancelled();
   return result;
  }catch(error){if(signal?.aborted||stale())throw cancelled();throw error;}finally{signal?.removeEventListener('abort',cancel);}
 };
 const selfRequest=(route,options={},responseType='json')=>{
  if(typeof route!=='string'||! /^[a-z][a-z0-9_-]*(?:\?[^\s#\\]*)?$/.test(route))throw sdkOwnedError(Error('插件业务接口路径无效'),'sdk.businessPath');
  const headers=new Headers(options.headers);
  if(headers.has('Authorization'))throw sdkOwnedError(Error('认证由平台维护，不能覆盖'),'sdk.authOverride');
  const method=(options.method||'GET').toUpperCase();
  if(!['GET','POST','PUT','PATCH','DELETE'].includes(method))throw sdkOwnedError(Error('插件业务请求方法无效'),'sdk.businessMethod');
  return request('/'+id+'/'+route,{method,headers,body:options.body,signal:options.signal,redirect:'error',responseType});
 };
 const resourceConfiguration=async()=>{
  if(resourceId===undefined)throw sdkOwnedError(Error('请从已发布资源入口打开'),'sdk.publishedRequired');
  const value=await request('/resources/'+encodeURIComponent(resourceId));
  if(value?.id!==resourceId||value?.plugin!==pluginId)throw sdkOwnedError(Error('资源配置来源不匹配'),'sdk.configSource');
  const active=value.versions?.find(v=>v.version_no===value.active_version_no);
  if(!active?.spec||active.status!=='formal'||!Number.isInteger(active.version_no)||active.version_no<1)throw sdkOwnedError(Error('资源尚无正式版本'),'sdk.formalMissing');
  if(active.spec.plugin!==pluginId)throw sdkOwnedError(Error('资源配置来源不匹配'),'sdk.configSource');
  return {resource_id:resourceId,version_no:active.version_no,config:{...(active.spec.config||{})}};
 };
 const resourceStats=async()=>{
  if(resourceId===undefined)throw sdkOwnedError(Error('请从已发布资源入口打开'),'sdk.publishedRequired');
  const value=await request('/resources/'+encodeURIComponent(resourceId));
  if(value?.id!==resourceId||value?.plugin!==pluginId)throw sdkOwnedError(Error('资源配置来源不匹配'),'sdk.configSource');
  const active=value.versions?.find(v=>v.version_no===value.active_version_no);
  if(!active?.spec||active.status!=='formal'||!Number.isInteger(active.version_no)||active.version_no<1)throw sdkOwnedError(Error('资源尚无正式版本'),'sdk.formalMissing');
  if(active.spec.plugin!==pluginId)throw sdkOwnedError(Error('资源配置来源不匹配'),'sdk.configSource');
  return request('/resources/'+encodeURIComponent(resourceId)+'/stats');
 };
 const resourceDocument=async(docId,options={})=>{
  if(resourceId===undefined)throw sdkOwnedError(Error('请从已发布资源入口打开'),'sdk.publishedRequired');
  if(typeof docId!=='string'||!docId.trim())throw sdkOwnedError(Error('文档标识无效'),'sdk.documentInvalid');
  const value=await request('/resources/'+encodeURIComponent(resourceId));
  if(value?.id!==resourceId||value?.plugin!==pluginId)throw sdkOwnedError(Error('资源配置来源不匹配'),'sdk.configSource');
  const active=value.versions?.find(v=>v.version_no===value.active_version_no);
  if(!active?.spec||active.status!=='formal'||!Number.isInteger(active.version_no)||active.version_no<1)throw sdkOwnedError(Error('资源尚无正式版本'),'sdk.formalMissing');
  if(active.spec.plugin!==pluginId)throw sdkOwnedError(Error('资源配置来源不匹配'),'sdk.configSource');
  return request('/resources/'+encodeURIComponent(resourceId)+'/document?doc_id='+encodeURIComponent(docId),{signal:options.signal});
 };
 const assetOptions=(options,allowed)=>{if(!options||typeof options!=='object'||Object.keys(options).some(k=>!allowed.includes(k)))throw sdkOwnedError(Error('公开资产参数无效'),'sdk.assetOptions');};
 const intakeAction=(route,payload,options={})=>request('/file-intake/'+route,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),signal:options.signal,redirect:'error'});
 const files={blob:async(fileId,options={})=>{
  if(typeof fileId!=='string'||! /^[A-Za-z0-9_-]{1,200}$/.test(fileId)||!['open','download'].includes(options.kind))throw sdkOwnedError(Error('文件引用无效'),'sdk.fileInvalid');
  const signal=lifecycleSignal?AbortSignal.any([lifecycleSignal,...(options.signal?[options.signal]:[])]):options.signal;if(signal?.aborted)throw sdkOwnedError(new DOMException('请求已取消','AbortError'),'sdk.requestCancelled');
  const result=typeof fileBlob==='function'?await fileBlob(fileId,{kind:options.kind,signal}):await request('/files/'+encodeURIComponent(fileId)+'/'+options.kind,{signal,redirect:'error',responseType:'blob'});
  if(signal?.aborted)throw sdkOwnedError(new DOMException('请求已取消','AbortError'),'sdk.requestCancelled');if(!(result instanceof Blob))throw sdkOwnedError(Error('文件未返回字节'),'sdk.fileBytes');return result;
 },projects:async()=>request('/projects'),
 preprocess:(payload,options={})=>intakeAction('preprocess',payload,options),
 recoverIntakeUpload:(uploadRef,options={})=>recoverIntakeUpload(payload=>intakeAction('uploads',payload,options),uploadRef,options),
 uploadIntake:(file,options={})=>intakeUpload(payload=>intakeAction('uploads',payload,options),file,{...options,signal:lifecycleSignal?AbortSignal.any([lifecycleSignal,...(options.signal?[options.signal]:[])]):options.signal}),
 list:async(options={})=>{
  assetOptions(options,['folder_id','includeIntake','signal']);const folder=options.folder_id;if(options.includeIntake!==undefined&&typeof options.includeIntake!=='boolean')throw sdkOwnedError(Error('临时原件参数无效'),'sdk.intakeFlagInvalid');
  if(folder!==undefined&&folder!==null&&typeof folder!=='string')throw sdkOwnedError(Error('文件夹标识无效'),'sdk.folderInvalid');
  const params=new URLSearchParams();if(folder)params.set('folder_id',folder);if(options.includeIntake===true)params.set('include_intake','true');return request('/files'+(params.size?'?'+params:''),{signal:options.signal});
 },folders:async()=>request('/folders'),upload:async(file,options={})=>{
  assetOptions(options,['purpose','saveOriginal','signal','onUploadProgress']);const purpose=options.purpose||'attachment';
  if(!['attachment','excel-intake'].includes(purpose)||!(file instanceof Blob)||typeof file.name!=='string'||options.saveOriginal!==undefined&&typeof options.saveOriginal!=='boolean'||options.onUploadProgress!==undefined&&typeof options.onUploadProgress!=='function')throw sdkOwnedError(Error('文件上传参数无效'),'sdk.uploadArgs');
  if(purpose==='excel-intake'&&(!/\.(xlsx|csv)$/i.test(file.name)||file.size>2*1024**3))throw sdkOwnedError(Error('整理入库支持不超过2GiB（2048MiB）的.xlsx和.csv文件'),'sdk.intakeFormat');
  const body=new FormData();body.append('file',file);return request('/files/upload'+(purpose==='excel-intake'?'?purpose=excel-intake&save_original='+String(options.saveOriginal===true):''),{method:'POST',body,signal:lifecycleSignal?AbortSignal.any([lifecycleSignal,...(options.signal?[options.signal]:[])]):options.signal,redirect:'error',...(options.onUploadProgress?{onUploadProgress:options.onUploadProgress}:{})});
 }};
const datasets={confirmSet:async(results,digest,options={})=>intakeAction('confirm-set',{results,result_set_digest:digest},options),view:async(datasetRef,options={})=>{
  assetOptions(options,['signal']);if(typeof datasetRef!=='string'||! /^[0-9a-f]{32}$/.test(datasetRef))throw sdkOwnedError(Error('数据集引用无效'),'sdk.datasetInvalid');
  return request('/library/datasets/'+datasetRef+'/view?limit=50&max_bytes=524288',{signal:options.signal});
 },remove:async(datasetRef,expectedDigest,options={})=>{
  assetOptions(options,['signal']);if(typeof datasetRef!=='string'||! /^[0-9a-f]{32}$/.test(datasetRef)||typeof expectedDigest!=='string'||! /^[0-9a-f]{64}$/.test(expectedDigest))throw sdkOwnedError(Error('数据集删除引用或摘要无效'),'sdk.datasetRemoveInvalid');
  return request('/library/datasets/'+datasetRef,{method:'DELETE',headers:{'Content-Type':'application/json'},body:JSON.stringify({expected_digest:expectedDigest}),signal:options.signal,redirect:'error'});
 },confirm:async(transactionRef,expectedDigest,options={})=>{
  assetOptions(options,['signal']);if(typeof transactionRef!=='string'||! /^[0-9a-f]{32}$/.test(transactionRef)||typeof expectedDigest!=='string'||! /^[0-9a-f]{64}$/.test(expectedDigest))throw sdkOwnedError(Error('数据集确认引用或摘要无效'),'sdk.datasetConfirmInvalid');
  return request('/library/datasets/transactions/'+transactionRef+'/confirm',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({expected_digest:expectedDigest}),signal:options.signal,redirect:'error'});
 },export:async(datasetRef,options={})=>{
  assetOptions(options,['signal']);if(typeof datasetRef!=='string'||! /^[0-9a-f]{32}$/.test(datasetRef))throw sdkOwnedError(Error('数据集引用无效'),'sdk.datasetInvalid');
  return request('/library/datasets/'+datasetRef+'/export',{method:'POST',signal:options.signal,redirect:'error'});
 }};
 const outputs={download:(ref,options={})=>{
  if(!ref||ref.kind!=='published_output'||typeof ref.file_id!=='string'||!/^([a-f0-9]{32})$/.test(ref.file_id))throw sdkOwnedError(new Error('invalid_output_reference'),'sdk.outputInvalid',{},"输出文件引用无效");
  const signal=lifecycleSignal?AbortSignal.any([lifecycleSignal,...(options.signal?[options.signal]:[])]):options.signal;
  return request('/outputs/'+ref.file_id,{responseType:'blob',signal,redirect:'error'});
 }};
 return {outputs,files,datasets,resource:{configuration:resourceConfiguration,stats:resourceStats,document:resourceDocument},http:{request:(route,options)=>typeof route==='string'&&route.startsWith('/')&&httpTransport?httpTransport.request(route,options):selfRequest(route,options),response:(route,options)=>{if(!httpTransport?.response)throw sdkOwnedError(Error('声明式流接口尚未接通'),'sdk.streamUnavailable');return httpTransport.response(route,options)},blob:(route,options)=>selfRequest(route,options,'blob')},query:(p,o)=>invoke('query',p,o),invoke:(p,o)=>invoke('invoke',p,o),downloadFile,authorization,
  runtime:{status:async()=>(await context()).runtime},
  settings:{get:async tenant=>administrator?request('/plugins/'+id+'/settings'+query(tenant)):(await context()).settings,
   update:(config,revision,tenant)=>request('/plugins/'+id+'/settings'+query(tenant),{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({config,expected_revision:revision})})},
  tenants:{list:()=>request('/tenants')},
  credentials:{status:tenant=>request('/settings/credentials'+query(tenant)),
   saveTavily:(key,tenant)=>request('/settings/credentials/tavily'+query(tenant),{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({access_key_secret:key,name:'Tavily'})})}
 };
}

// Public, volatile UI helpers. No persisted fields, identity data or business events.
function uiElementKey(element, root) {
 const row=element.parentElement?.closest('[data-case-id],[data-task-id],[data-row-id],[data-ui-key],tr[aria-label]');
 const rowKey=row&&root.contains(row)?['data-case-id','data-task-id','data-row-id','data-ui-key','aria-label'].map(k=>row.getAttribute(k)||'').join('|'):'';
 const direct=['data-ui-key','id','name','aria-label','data-field'].map(k=>element.getAttribute(k)||'');
 let label='';
 if(!direct.some(Boolean)){
  if(element.tagName==='SUMMARY'){const details=element.closest('details');label=details?.getAttribute('data-ui-key')||element.textContent.trim();}
  else if(element.tagName==='BUTTON')label=element.textContent.trim();
  else if(element.tagName==='DETAILS')label=element.querySelector(':scope > summary')?.textContent.trim()||'';
  else if(element.labels?.length)label=[...element.labels].map(l=>l.textContent.trim()).join('|');
 }
 if(!direct.some(Boolean)&&!label)return null;
 return JSON.stringify([element.tagName,element.getAttribute('type')||'',rowKey,direct,label]);
}
function uiFind(root,key) {
 if(!key)return null;
 const matches=[...root.querySelectorAll('input,textarea,select,button,summary,details,[tabindex]')].filter(e=>uiElementKey(e,root)===key);
 return matches.length===1?matches[0]:null;
}
function createViewState(root) {
 const doc=root.ownerDocument,win=doc.defaultView;
 let alive=true,lastKey,composing=false,pending=null,depth=0,generation=0;
 const start=()=>{composing=true;generation++;},end=()=>{composing=false;const next=pending,stamp=++generation;pending=null;if(next)queueMicrotask(()=>{if(alive&&stamp===generation&&next.key===lastKey)render(next.key,next.paint)})};
 root.addEventListener('compositionstart',start,true);root.addEventListener('compositionend',end,true);
 function render(key,paint) {
  if(!alive)return;
  if(depth)return paint();
  if(key!==lastKey){composing=false;pending=null;generation++;}
  if(composing&&key===lastKey){pending={key,paint};return;}
  pending=null;generation++;
  const same=key===lastKey,active=doc.activeElement,focus=same&&root.contains(active)?uiElementKey(active,root):null;
  const selection=focus&&['INPUT','TEXTAREA'].includes(active.tagName)&&typeof active.selectionStart==='number'?[active.selectionStart,active.selectionEnd,active.selectionDirection]:null;
  const ancestor=[],inside=[],expanded=[];
  if(same){
   for(let parent=root;parent;parent=parent.parentElement)ancestor.push({element:parent,x:parent.scrollLeft,y:parent.scrollTop});
   ancestor.push({element:win,x:win.scrollX,y:win.scrollY});
   for(const element of root.querySelectorAll('*')){
    if(element.scrollTop||element.scrollLeft){const identifier=element.getAttribute('data-ui-key')||element.id;const cls=typeof element.className==='string'?element.className:'';inside.push({identifier,tag:element.tagName,cls,x:element.scrollLeft,y:element.scrollTop,follow:element.dataset.dshScrollPolicy==='follow-end'&&element.scrollHeight-element.clientHeight-element.scrollTop<3});}
    if(element.tagName==='DETAILS'){const id=uiElementKey(element,root);if(id)expanded.push({id,open:element.open});}
   }
  }
  let result;depth++;
  try{result=paint();lastKey=key;}finally{depth--;}
  if(!alive||!same||!root.isConnected)return result;
  for(const item of expanded){const element=uiFind(root,item.id);if(element)element.open=item.open;}
  for(const item of inside){const matches=[...root.querySelectorAll('*')].filter(e=>item.identifier?(e.getAttribute('data-ui-key')||e.id)===item.identifier:e.tagName===item.tag&&e.className===item.cls);if(matches.length===1){const element=matches[0];element.scrollLeft=item.x;element.scrollTop=item.follow?element.scrollHeight:item.y;}}
  // An explicit navigation/dialog focus takes priority over restoration.
  if(focus&&!active.isConnected&&(doc.activeElement===doc.body||doc.activeElement===doc.documentElement)){
   const element=uiFind(root,focus);
   if(element&&!element.matches(':disabled')&&element.getClientRects().length&&win.getComputedStyle(element).visibility!=='hidden'&&!element.closest('[hidden],[inert]')){
    element.focus({preventScroll:true});
    if(selection&&typeof element.setSelectionRange==='function'){try{element.setSelectionRange(Math.min(selection[0],element.value.length),Math.min(selection[1],element.value.length),selection[2])}catch{/* Non-text inputs have no selection. */}}
   }
  }
  for(const item of ancestor){if(item.element===win)win.scrollTo({left:item.x,top:item.y,behavior:'instant'});else if(item.element.isConnected){item.element.scrollLeft=item.x;item.element.scrollTop=item.y;}}
  return result;
 }
 return {render,destroy(){alive=false;pending=null;generation++;root.removeEventListener('compositionstart',start,true);root.removeEventListener('compositionend',end,true);}};
}
const uiInputs=new WeakMap();
export function installUiInteraction(doc=document) {
 if(uiInputs.has(doc))return uiInputs.get(doc);
 const html=doc.documentElement,style=doc.createElement('style');style.dataset.dshInteraction='true';
 style.textContent=`html[data-dsh-input=pointer] :is(input,textarea,select,button,summary,[tabindex]):focus{outline:none!important}html[data-dsh-input=pointer] :is(input,textarea,select):focus{box-shadow:none!important}html[data-dsh-input=pointer] .switch:focus-within{outline:none!important;box-shadow:none!important}html[data-dsh-input=keyboard] :is(input,textarea,select,button,summary,[tabindex]):focus{outline:2px solid var(--accent,#4176e6)!important;outline-offset:2px}html[data-dsh-input=keyboard] .switch:focus-within{outline:2px solid var(--accent,#4176e6);outline-offset:2px}`;
 doc.head.append(style);html.dataset.dshInput='keyboard';
 const pointer=()=>{html.dataset.dshInput='pointer';};
 const keyboard=e=>{const editing=e.target?.matches?.('textarea,input:not([type=checkbox]):not([type=radio]),[contenteditable=true]');if(!e.isComposing&&(e.key==='Tab'||!editing&&['ArrowUp','ArrowDown','ArrowLeft','ArrowRight','Home','End','PageUp','PageDown','Enter',' '].includes(e.key)))html.dataset.dshInput='keyboard';};
 doc.addEventListener('pointerdown',pointer,true);doc.addEventListener('mousedown',pointer,true);doc.addEventListener('touchstart',pointer,{capture:true,passive:true});doc.addEventListener('keydown',keyboard,true);
 const result={destroy(){doc.removeEventListener('pointerdown',pointer,true);doc.removeEventListener('mousedown',pointer,true);doc.removeEventListener('touchstart',pointer,true);doc.removeEventListener('keydown',keyboard,true);style.remove();delete html.dataset.dshInput;uiInputs.delete(doc);}};uiInputs.set(doc,result);return result;
}
// The returned binding retains legacy ui for bundled consumers; named-only interaction can omit the client.
export const createProfessionalClient=/* @__PURE__ */ Object.assign(createProfessionalClientFactory,{ui:{createViewState,installUiInteraction}});


// Standard SHA-256, keeping only a 256KiB read and the final incomplete block.
const INTAKE_SHA_K=new Uint32Array([0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2]);
class IntakeSha256{
 constructor(){this.state=new Uint32Array([0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19]);this.tail=new Uint8Array();this.length=0;this.words=new Uint32Array(64);}
 update(bytes){this.length+=bytes.length;let data=bytes;if(this.tail.length){data=new Uint8Array(this.tail.length+bytes.length);data.set(this.tail);data.set(bytes,this.tail.length);}let offset=0;for(;offset+64<=data.length;offset+=64)this.block(data,offset);this.tail=data.slice(offset);}
 block(data,offset){const w=this.words,r=(v,n)=>(v>>>n)|(v<<(32-n));for(let i=0;i<16;i++){const k=offset+i*4;w[i]=(data[k]<<24)|(data[k+1]<<16)|(data[k+2]<<8)|data[k+3];}for(let i=16;i<64;i++){const a=w[i-15],b=w[i-2];w[i]=(w[i-16]+(r(a,7)^r(a,18)^(a>>>3))+w[i-7]+(r(b,17)^r(b,19)^(b>>>10)))>>>0;}let[a,b,c,d,e,f,g,h]=this.state;for(let i=0;i<64;i++){const t1=(h+(r(e,6)^r(e,11)^r(e,25))+((e&f)^(~e&g))+INTAKE_SHA_K[i]+w[i])>>>0;const t2=((r(a,2)^r(a,13)^r(a,22))+((a&b)^(a&c)^(b&c)))>>>0;h=g;g=f;f=e;e=(d+t1)>>>0;d=c;c=b;b=a;a=(t1+t2)>>>0;}[a,b,c,d,e,f,g,h].forEach((v,i)=>this.state[i]=(this.state[i]+v)>>>0);}
 digest(){const end=new Uint8Array(this.tail.length<56?64:128);end.set(this.tail);end[this.tail.length]=128;const bits=BigInt(this.length)*8n;for(let i=0;i<8;i++)end[end.length-1-i]=Number((bits>>BigInt(i*8))&255n);for(let i=0;i<end.length;i+=64)this.block(end,i);return Array.from(this.state,v=>v.toString(16).padStart(8,'0')).join('');}
}
export async function intakeFileSha256(file,onProgress,signal){
 const hash=new IntakeSha256();for(let offset=0;offset<file.size;offset+=256*1024){signal?.throwIfAborted();const bytes=new Uint8Array(await file.slice(offset,offset+256*1024).arrayBuffer());signal?.throwIfAborted();hash.update(bytes);onProgress?.({stage:'checking',loaded:Math.min(offset+bytes.length,file.size),total:file.size});await new Promise(resolve=>setTimeout(resolve,0));}return hash.digest();
}
async function intakeUpload(action,file,options={}){
 if(!(file instanceof Blob)||typeof file.name!=='string')throw sdkOwnedError(Error('请选择文件'),'sdk.fileRequired');
 if(file.size>2*1024**3)throw sdkOwnedError(Error('单文件最多2GiB（2048MiB），未上传'),'sdk.fileTooLarge');
 const signal=options.signal;signal?.throwIfAborted();const sha=await intakeFileSha256(file,options.onUploadProgress,signal);
 const key=options.idempotencyKey||'intake-'+Array.from(crypto.getRandomValues(new Uint8Array(16)),v=>v.toString(16).padStart(2,'0')).join('');
 let receipt=options.resumeUploadRef?await action({action:'status',upload_ref:options.resumeUploadRef}):await action({action:'begin',name:file.name,content_type:file.type||'application/octet-stream',size_bytes:file.size,content_sha256:sha,idempotency_key:key,...(options.folderId?{folder_id:options.folderId}:{}),purpose:'file-intake',save_original:options.saveOriginal===true});
 if(receipt.content_sha256!==sha||receipt.size_bytes!==file.size)throw sdkOwnedError(Error('重选的文件与上传记录不同，请重新选择原文件'),'sdk.resumeMismatch');
 if(receipt.file_ref)return receipt;
 if(!['uploading','sealed','publishing'].includes(receipt.state))throw sdkUploadStateError(receipt);
 await options.onCheckpoint?.({upload_ref:receipt.upload_ref,content_sha256:sha,size_bytes:file.size,name:file.name,idempotency_key:key});
 while(receipt.state!=='sealed'&&receipt.state!=='publishing'&&receipt.received_bytes<file.size){
  signal?.throwIfAborted();const offset=receipt.received_bytes,bytes=new Uint8Array(await file.slice(offset,offset+256*1024).arrayBuffer());let binary='';for(let i=0;i<bytes.length;i+=8192)binary+=String.fromCharCode(...bytes.subarray(i,i+8192));
  const next=await action({action:'append',upload_ref:receipt.upload_ref,offset,content_base64:btoa(binary)});
  if(next.received_bytes!==offset+bytes.length)throw sdkOwnedError(Error('上传偏移回执不一致，请重新核对'),'sdk.uploadOffset');
  receipt={...receipt,...next};options.onUploadProgress?.({stage:'uploading',loaded:receipt.received_bytes,total:file.size});
 }
 signal?.throwIfAborted();options.onUploadProgress?.({stage:'verifying',loaded:file.size,total:file.size});
 if(receipt.state!=='sealed'&&receipt.state!=='publishing')receipt={...receipt,...await action({action:'seal',upload_ref:receipt.upload_ref,expected_version:receipt.version})};
 return action({action:'publish',upload_ref:receipt.upload_ref,expected_version:receipt.version,idempotency_key:'publish-'+receipt.upload_ref});
}

// Recover the existing authenticated transaction; never allocates or sends source bytes.
async function recoverIntakeUpload(action,uploadRef,options={}){
 if(typeof uploadRef!=='string'||!uploadRef||uploadRef.length>128)throw sdkOwnedError(Error('invalid_upload_request'),'sdk.recoveryInvalid',{},"上传恢复请求无效");
 let receipt=await action({action:'status',upload_ref:uploadRef});
 if(options.finalize!==true||receipt.file_ref)return receipt;
 if(receipt.state==='uploading'){
  if(!Number.isSafeInteger(receipt.size_bytes)||receipt.size_bytes<1||receipt.received_bytes!==receipt.size_bytes)throw sdkOwnedError(Error('upload_incomplete'),'sdk.recoveryIncomplete',{},"上传尚未完成");
  receipt={...receipt,...await action({action:'seal',upload_ref:uploadRef,expected_version:receipt.version})};
 }
 if(!['sealed','publishing'].includes(receipt.state))throw (receipt.state==='expired'?sdkOwnedError(Error('upload_expired'),'sdk.recoveryExpired',{},"上传暂存已过期，请重新上传"):sdkOwnedError(Error('upload_not_open'),'sdk.recoveryNotOpen',{},"上传尚未就绪，无法继续发布"));
 return action({action:'publish',upload_ref:uploadRef,expected_version:receipt.version,idempotency_key:'publish-'+uploadRef});
}

/** Trusted manifest routes only. This broker never accepts plugin-provided declarations. */
export function createDeclaredUiHttp({ routes, fetchResponse, signal, ensureCurrent }) {
    const invalid = () => sdkOwnedError(Error('插件 HTTP 声明或请求无效'),'sdk.httpInvalid');
    const decode = (value) => { try {
        return decodeURIComponent(value);
    }
    catch {
        throw invalid();
    } };
    const safeSegment = (value) => {
        const decoded = decode(value);
        if (!decoded || decoded === '.' || decoded === '..' || /[/\\\u0000-\u001f\u007f]/.test(decoded))
            throw invalid();
        return decoded;
    };
    const declared = [];
    if (routes !== undefined) {
        if (!Array.isArray(routes) || routes.length > 128)
            throw invalid();
        for (const route of routes) {
            if (!route || typeof route !== 'object' || typeof route.path !== 'string' || !/^\/(?!\/)/.test(route.path) || /[?#\\\s]/.test(route.path))
                throw invalid();
            const segments = route.path.slice(1).split('/');
            if (!segments.length || segments.some((part) => !/^\{[A-Za-z_][A-Za-z0-9_]*\}$/.test(part) && !/^[-A-Za-z0-9_.]+$/.test(part)))
                throw invalid();
            if (segments.some((part) => part === '.' || part === '..'))
                throw invalid();
            if (!Array.isArray(route.methods) || !route.methods.length || route.methods.some((method) => typeof method !== 'string' || !['GET', 'POST', 'PUT', 'PATCH', 'DELETE'].includes(method)))
                throw invalid();
            if (!['json', 'stream'].includes(route.response))
                throw invalid();
            declared.push({ segments: [...segments], methods: [...route.methods], response: route.response });
        }
    }
    const check = () => { ensureCurrent(); if (signal.aborted)
        throw sdkOwnedError(new DOMException('插件页面已离开', 'AbortError'),'sdk.pageLeft'); };
    const resolve = (input, options, kind) => {
        check();
        if (typeof input !== 'string' || input.length > 8192 || !input.startsWith('/') || input.startsWith('//') || /[#\\\u0000-\u0020\u007f]/.test(input))
            throw invalid();
        const path = input.startsWith('/api/v1/') ? input.slice(7) : input;
        const [pathname, ...queryParts] = path.split('?');
        if (queryParts.length > 1)
            throw invalid();
        const parts = pathname.slice(1).split('/');
        parts.forEach(safeSegment);
        const query = new URLSearchParams(queryParts[0] || '');
        for (const key of query.keys())
            if (/^(token|access_token|authorization|cookie|tenant_id|account_id)$/i.test(key))
                throw invalid();
        const method = (options.method || 'GET').toUpperCase();
        // Prefer an exact declaration for the requested method; conflicts fail closed.
        const matches = declared.filter(route => route.segments.length === parts.length && route.segments.every((part, index) => part.startsWith('{') || part === parts[index]));
        const methodMatches=matches.filter(route=>route.methods.includes(method));
        const exact = methodMatches.filter(route => !route.segments.some(part => part.startsWith('{'))), candidates = exact.length ? exact : methodMatches;
        if (!candidates.length || candidates.some(route => route.response !== kind || !route.methods.includes(method)))
            throw invalid();
        if (options.credentials !== undefined || options.redirect !== undefined || options.mode !== undefined || options.referrer !== undefined || options.referrerPolicy !== undefined || options.keepalive !== undefined)
            throw invalid();
        const headers = new Headers(options.headers);
        for (const key of headers.keys())
            if (!['accept', 'content-type', 'if-match', 'x-dsh-request-id'].includes(key.toLowerCase()))
                throw invalid();
        return { path, init: { method, headers, body: options.body, signal: options.signal ? AbortSignal.any([signal, options.signal]) : signal, redirect: 'error' } };
    };
    const receive = async (path, options, kind) => {
        const target = resolve(path, options, kind);
        if (target.init.signal.aborted)
            throw sdkOwnedError(new DOMException('请求已取消', 'AbortError'),'sdk.requestCancelled');
        const response = await fetchResponse(target.path, target.init);
        try {check()} catch(error) {void response.body?.cancel().catch(()=>{});throw error}
        if (target.init.signal.aborted) {
            void response.body?.cancel().catch(()=>{});
            throw sdkOwnedError(new DOMException('请求已取消', 'AbortError'),'sdk.requestCancelled');
        }
        if (!response.ok) {
            const failure = await readErrorBody(response,{ensureCurrent:check,signal:target.init.signal});
            check();
            if(target.init.signal.aborted)throw sdkOwnedError(new DOMException('请求已取消','AbortError'),'sdk.requestCancelled');
            const rawDetail=failure?.detail;
            const message=typeof rawDetail==='string'?rawDetail.slice(0,4096):typeof rawDetail?.message==='string'?rawDetail.message.slice(0,4096):undefined;
            const code=typeof rawDetail?.code==='string'&&/^[a-z][a-z0-9_]{0,79}$/.test(rawDetail.code)?rawDetail.code:undefined;
            // Generic bounded public JSON only. Business DTO interpretation belongs to its consumer.
            let nodes=0,bytes=0;
            const project=(value,depth=0)=>{
              if(++nodes>64||depth>4)throw Error('public_error_detail_limit');
              if(value===null||typeof value==='boolean')return value;
              if(typeof value==='number'){if(!Number.isFinite(value))throw Error('public_error_detail_invalid');return value}
              if(typeof value==='string'){bytes+=new TextEncoder().encode(value).length;if(value.length>2048||bytes>8192)throw Error('public_error_detail_limit');return value}
              if(Array.isArray(value)){if(value.length>32)throw Error('public_error_detail_limit');return value.map(item=>project(item,depth+1))}
              if(typeof value!=='object'||Object.getPrototypeOf(value)!==Object.prototype)throw Error('public_error_detail_invalid');
              const entries=Object.entries(value);if(entries.length>32)throw Error('public_error_detail_limit');const result={};
              for(const [key,item]of entries){if(['__proto__','constructor','prototype'].includes(key))throw Error('public_error_detail_invalid');if(/authorization|cookie|password|secret|token|api[_-]?key|credential/i.test(key))continue;bytes+=new TextEncoder().encode(key).length;if(bytes>8192)throw Error('public_error_detail_limit');result[key]=project(item,depth+1)}
              return result;
            };
            let detail;try{detail=rawDetail===undefined?undefined:project(rawDetail)}catch(error){throw sdkOwnedError(Object.assign(new Error(`HTTP ${response.status}：错误详情超出公开预算或格式无效`),{status:response.status,httpStatus:response.status,code:error.message}),'sdk.httpDetailInvalid',value=>({status:value.status}),"HTTP {{status}}：错误详情超出公开预算或格式无效")}
            throw attachMessageDescriptor(Object.assign(new Error(typeof detail === 'string' ? detail : typeof detail?.message === 'string' ? detail.message : `HTTP ${response.status}`), { status: response.status, httpStatus: response.status, detail, ...(code?{code}:{}) }),failure);
        }
        if (kind === 'json') {
            const body = await response.json();
            check();
            if (target.init.signal.aborted)
                throw sdkOwnedError(new DOMException('请求已取消', 'AbortError'),'sdk.requestCancelled');
            return body;
        }
        if (!response.body)
            throw sdkOwnedError(Error('流式响应为空'),'sdk.streamEmpty');
        const reader = response.body.getReader(), activeSignal = target.init.signal;
        let closed = false, streamController;
        const cleanup = () => activeSignal.removeEventListener('abort', abort);
        const abort = () => { if (closed)
            return; closed = true; cleanup(); void reader.cancel().catch(() => { }); streamController?.error(sdkOwnedError(new DOMException('请求已取消', 'AbortError'),'sdk.requestCancelled')); };
        const stream = new ReadableStream({
            start(controller) { streamController = controller; activeSignal.addEventListener('abort', abort, { once: true }); if (activeSignal.aborted)
                abort(); },
            async pull(controller) { try {
                check();
                const result = await reader.read();
                check();
                if (activeSignal.aborted)
                    throw sdkOwnedError(new DOMException('请求已取消', 'AbortError'),'sdk.requestCancelled');
                if (closed)
                    return;
                if (result.done) {
                    closed = true;
                    cleanup();
                    reader.releaseLock();
                    controller.close();
                }
                else
                    controller.enqueue(result.value);
            }
            catch (error) {
                if (!closed) {
                    closed = true;
                    cleanup();
                    void reader.cancel().catch(() => { });
                    controller.error(error);
                }
            } },
            cancel(reason) { if (!closed) {
                closed = true;
                cleanup();
                return reader.cancel(reason);
            } }
        }, { highWaterMark: 0 });
        return new Response(stream, { status: response.status, statusText: response.statusText, headers: response.headers });
    };
    return { request: (path, options = {}) => receive(path, options, 'json'), response: (path, options = {}) => receive(path, options, 'stream') };
}

// Shared opt-in call stream decoder. Tokens, identity and transport stay with the host.
export async function readCallResponse(response,{onEvent,ensureCurrent=()=>{},signal,expectedNamespace}={}) {
 const fail=()=>Object.assign(sdkOwnedError(new Error('调用事件流无效，请核对当前记录'),'error.streamInvalid'),{code:'CALL_STREAM_INVALID'});
 const current=()=>{if(signal?.aborted)throw sdkOwnedError(new DOMException('调用已取消','AbortError'),'sdk.callCancelled');ensureCurrent();};
 current();const type=(response.headers.get('content-type')||'').split(';')[0].trim().toLowerCase();
 if(type==='application/json'||type.endsWith('+json')){const value=await response.json();current();if(typeof onEvent==='function')onEvent({type:'observation_gap',code:'observation_unavailable'});return value;}
 if(type!=='application/x-ndjson'||typeof onEvent!=='function'||!response.body)throw fail();
 const reader=response.body.getReader(),decoder=new TextDecoder('utf-8',{fatal:true});let pending='',sequence=0,terminal=false,result;
 const validActivity=data=>{
  if(!data||Object.keys(data).sort().join(',')!=='label,operation,urls'||!['planning','searching','reading','source_found','writing','checking','saving'].includes(data.operation)||typeof data.label!=='string'||new TextEncoder().encode(data.label).length>2048||!Array.isArray(data.urls)||data.urls.length>8)return false;
  return data.urls.every(value=>{try{if(typeof value!=='string'||value.length>4096||/[\x00-\x20]/.test(value))return false;const u=new URL(value),h=u.hostname.toLowerCase();return ['http:','https:'].includes(u.protocol)&&!u.username&&!u.password&&!u.hash&&(!u.port||['80','443'].includes(u.port))&&h.includes('.')&&!/^(?:127\.|10\.|192\.168\.|169\.254\.|172\.(?:1[6-9]|2[0-9]|3[01])\.|0\.)/.test(h)&&!h.endsWith('.local')&&!h.endsWith('.internal')&&![...u.searchParams.keys()].some(k=>/token|password|secret|credential|signature|api_?key/i.test(k));}catch{return false;}});
 };
 const frame=line=>{current();if(terminal)throw fail();let e;try{e=JSON.parse(line);}catch{throw fail();}
  if(!e||typeof e!=='object'||Array.isArray(e))throw fail();
  if(e.type==='result'){if(Object.keys(e).sort().join(',')!=='data,type')throw fail();terminal=true;result=e.data;return;}
  if(e.type==='error'){
   terminal=true;
   const error=Object.assign(new Error('研究调用未完成，请查看当前记录'),{code:/^[a-z][a-z0-9_]{0,79}$/.test(e.detail)?e.detail:'CALL_STREAM_FAILED'});
   const owns=typeof expectedNamespace==='string'&&/^[a-z][a-z0-9_.-]{0,63}$/.test(expectedNamespace);
   throw sdkOwnedError(attachMessageDescriptor(error,{code:e.code,...(owns?{message_descriptor:e.message_descriptor}:{})},{expectedNamespace:owns?expectedNamespace:undefined}),'error.streamFailed');
  }
  if(e.type==='heartbeat')return;
  if(e.type==='observation_gap'){if(Object.keys(e).sort().join(',')!=='code,type'||e.code!=='observation_incomplete')throw fail();onEvent(e);return;}
  if(e.type==='activity'){if(Object.keys(e).sort().join(',')!=='data,sequence,type'||e.sequence!==sequence+1||!validActivity(e.data)||new TextEncoder().encode(line).length>8192)throw fail();sequence=e.sequence;onEvent(e);return;}
  if(e.type==='progress'||e.type==='budget'){onEvent(e);return;}throw fail();
 };
 const abort=()=>reader.cancel().catch(()=>{});signal?.addEventListener('abort',abort,{once:true});
 try{while(true){current();const {value,done}=await reader.read();current();pending+=decoder.decode(value,{stream:!done});let end;while((end=pending.indexOf('\n'))>=0){const line=pending.slice(0,end);pending=pending.slice(end+1);if(line.trim())frame(line);}if(pending.length>16*1024*1024)throw fail();if(done){if(pending.trim())frame(pending);if(!terminal)throw fail();return result;}}}
 finally{signal?.removeEventListener('abort',abort);await reader.cancel().catch(()=>{});reader.releaseLock();}
}
