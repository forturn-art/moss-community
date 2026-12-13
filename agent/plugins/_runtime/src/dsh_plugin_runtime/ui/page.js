import {createProfessionalClient,uploadRequest,readCallResponse,getSdkErrorMessage,resolveMessage,parseMessageDescriptor,attachMessageDescriptor,readErrorBody,createTextBindings} from './_api-client.js';
createProfessionalClient.ui?.installUiInteraction(document);
const element=document.querySelector('#plugin'),themeToggle=document.querySelector('#theme-toggle');
const token=()=>localStorage.getItem('dsh_token')||'',account=()=>localStorage.getItem('dsh_account')||'';
let mounts=[],generation=0,currentToken=token(),currentAccount=account(),dirty=false,controller=null,closed=false;
let localeHost,localeTools,bindings,stopLocale,unsubscribeLocale;
const ownErrors=new WeakSet();
const ownError=(key,message,params={})=>{const error=new Error(message);ownErrors.add(error);return localeTools?localeTools.withHostedMessage(error,key,params):error;};
async function transport(operation){
 try{return await operation()}catch(error){
  if(error&&typeof error==='object'&&error.name!=='AbortError'){ownErrors.add(error);try{localeTools?.withHostedMessage(error,'error.transport')}catch{/* Display metadata must preserve the original failure. */}}
  throw error;
 }
}
function showTheme(dark){
 document.documentElement.setAttribute('data-theme',dark?'dark':'light');
 if(themeToggle){themeToggle.setAttribute('aria-pressed',String(dark));themeToggle.textContent=localeHost?localeHost.client.t('platform.hosted',dark?'page.themeLight':'page.themeDark',{},dark?'切换到浅色':'切换到深色'):dark?'切换到浅色':'切换到深色';}
}
showTheme(false);
themeToggle?.addEventListener('click',()=>showTheme(document.documentElement.getAttribute('data-theme')!=='dark'));
const localeReady=import('./_localization/index.js').then(tools=>{
 if(closed)return;
 localeTools=tools;
 localeHost=tools.createLocalizationHost({readSession(){const session=token();return{token:session,identity:session?JSON.stringify([session,account()]):''}},fetch:(...args)=>fetch(...args),eventTarget:window,document});
 stopLocale=localeHost.start();void tools.registerHosted(localeHost.client);
 bindings=createTextBindings({namespace:'platform.hosted',messages:tools.HOSTED_BASE,localization:localeHost.client,document});
 const paint=()=>{if(closed)return;const locale=localeHost.client.getLocale().effective_locale;void tools.registerHosted(localeHost.client,locale).catch(()=>{});document.title=localeHost.client.t('platform.hosted','page.title');document.querySelector('#page-controls')?.setAttribute('aria-label',localeHost.client.t('platform.hosted','page.navigation'));showTheme(document.documentElement.getAttribute('data-theme')==='dark');};
 unsubscribeLocale=localeHost.client.subscribeLocale(paint);paint();void localeHost.client.refresh().catch(()=>{});
 return localeHost;
}).catch(()=>undefined); // Optional display infrastructure cannot grant or block business access.
function showError(error,owner){
 const text=()=>{const display=localeTools?.describeHostedError(error,{getSdkErrorMessage,expectedNamespace:owner});return resolveMessage(localeHost?.client,display?display.user:String(error?.message??error));};
 element.replaceChildren();if(bindings)bindings.text(element,text);else element.textContent=text();
}
function destroyMounts(){const previous=mounts;mounts=[];previous.forEach(m=>m?.destroy?.());}
const confirmDiscard=()=>Promise.resolve(window.confirm(localeHost?localeHost.client.t('platform.hosted','confirm.message',{},'当前内容尚未保存，确定放弃修改？'):'当前内容尚未保存，确定放弃修改？'));
window.addEventListener('pagehide',()=>{closed=true;controller?.abort();destroyMounts();bindings?.destroy();unsubscribeLocale?.();stopLocale?.();localeHost?.client.dispose();});
window.addEventListener('beforeunload',event=>{if(dirty){event.preventDefault();event.returnValue='';}});
function requestLogin(){
 const path=document.querySelector('meta[name="dsh-login-path"]')?.content;
 if(typeof path!=='string'||!path.startsWith('/')||path.startsWith('//'))return;
 const target=new URL(path,location.origin);if(target.origin!==location.origin)return;
 target.searchParams.set('return_to',location.pathname+location.search);location.assign(target.href);
}
async function start(){
 const active=++generation,selectedToken=currentToken,selectedAccount=currentAccount;
 let providerNamespace;
 controller?.abort();controller=new AbortController();const signal=controller.signal;
 destroyMounts();dirty=false;element.replaceChildren();
 const current=()=>!closed&&!signal.aborted&&active===generation&&selectedToken===token()&&selectedAccount===account();
 const ensure=()=>{if(!current())throw ownError('error.stale','账号或插件已变化，请重新进入。');};
 async function call(name,payload,options={}){
  ensure();const response=await transport(()=>fetch(new URL(name,location.href),{method:payload?'POST':'GET',signal:options.readOnly===true?options.signal:options.signal?AbortSignal.any([signal,options.signal]):signal,headers:{Authorization:`Bearer ${selectedToken}`,...(payload?{'Content-Type':'application/json'}:{}),...(options.requestId?{'X-DSH-Request-ID':options.requestId}:{}),...(typeof options.onEvent==='function'?{Accept:'application/x-ndjson'}:{}),...(options.usageKind==='test'?{'X-DSH-Usage-Kind':'test'}:{})},...(payload?{body:JSON.stringify(payload)}:{}),cache:'no-store'}));
  if(response.status===401)requestLogin();
  if(!response.ok){const body=await readErrorBody(response,{ensureCurrent:ensure,signal:options.signal});ensure();const error=Object.assign(new Error(response.status===401?'请先登录 Moss Agent，再打开插件。':`插件请求失败（HTTP ${response.status}），请核对权限或运行状态。`),{httpStatus:response.status,body});if(providerNamespace)attachMessageDescriptor(error,body,{expectedNamespace:providerNamespace});ownErrors.add(error);if(localeTools)localeTools.withHostedMessage(error,response.status===401?'page.login':'page.callFailed',{status:response.status});throw error;}
  const body=await readCallResponse(response,{onEvent:options.onEvent,ensureCurrent:ensure,signal:options.signal,expectedNamespace:providerNamespace});ensure();return body;
 }
 try{
  await localeReady;ensure();
  const params=new URLSearchParams(location.search),methodId=params.get('method'),view=params.get('view')==='admin'?'admin':'front';
  const resources=params.getAll('resource_id');
  if(resources.length>1||(resources.length===1&&!resources[0].trim()))throw ownError('page.resourceInvalid','资源标识无效，请从明确的已发布资源入口打开。');
  const resourceId=resources.length===1?resources[0]:undefined,identityPath=methodId?'methods/'+encodeURIComponent(methodId)+'/views/'+view+'/identity':'identity';
  const {identity,ui}=await call(identityPath);
  if(typeof ui?.module!=='string'||!/^assets\/[\w.-]+\.js$/.test(ui.module))throw ownError('error.manifest','插件页面声明无效');
  const pluginId=decodeURIComponent(location.pathname.split('/').at(-2));
  providerNamespace=ui.localization?.namespace===pluginId?pluginId:undefined;
  if(localeHost){
   const lease=await localeHost.acquireResources({pluginId,ui,signal,ensureCurrent:ensure,revalidate:async({signal:readSignal})=>{
    try{const fresh=await call(identityPath,undefined,{signal:readSignal,readOnly:true});if(JSON.stringify(fresh.identity)!==JSON.stringify(identity))throw ownError('error.stale','账号或插件已变化，请重新进入。');return fresh.ui;}
    catch(error){if(current()){controller.abort();destroyMounts();showError(error,providerNamespace);}throw error;}
   }}).catch(error=>{if(error?.name==='AbortError')throw error;return undefined});if(lease)mounts.push(lease);
  }
  ensure();const module=await import(new URL(ui.module,location.href));ensure();
  const request=async(path,options={})=>{ensure();const{responseType,readOnly,onUploadProgress,...init}=options;const headers=new Headers(init.headers);headers.set('Authorization','Bearer '+selectedToken);const response=await transport(()=>(onUploadProgress?uploadRequest:fetch)('/api/v1'+path,{...(onUploadProgress?{onUploadProgress}:{}),...init,headers,signal:readOnly===true?init.signal:init.signal?AbortSignal.any([signal,init.signal]):signal,cache:'no-store'}));if(response.status===401)requestLogin();if(!response.ok){const failure=await readErrorBody(response,{ensureCurrent:ensure,signal:init.signal});ensure();const original=typeof failure?.detail==='string'?failure.detail:'请求失败（HTTP '+response.status+'）';const error=Object.assign(new Error(original),{httpStatus:response.status,body:failure});if(providerNamespace)attachMessageDescriptor(error,failure,{expectedNamespace:providerNamespace});if(typeof failure?.detail!=='string'){ownErrors.add(error);if(localeTools)localeTools.withHostedMessage(error,'error.request',{status:response.status});}throw error;}const body=responseType==='blob'?await response.blob():await response.json();ensure();return body;};
  const client=createProfessionalClient({pluginId,resourceId,identity,request,call,httpRoutes:ui.http_routes,ensureCurrent:ensure,fetchResponse:(path,init)=>{ensure();const headers=new Headers(init.headers);headers.set('Authorization','Bearer '+selectedToken);return transport(()=>fetch('/api/v1'+path,{...init,headers,redirect:'error'}))},fileBlob:(fileId,options)=>request(`/files/${encodeURIComponent(fileId)}/${options.kind}`,{signal:options.signal,responseType:'blob',redirect:'error'}),lifecycleSignal:signal,
   cancelCall:requestId=>fetch(new URL('cancel',location.href),{method:'POST',headers:{Authorization:'Bearer '+selectedToken,'Content-Type':'application/json'},body:JSON.stringify({request_id:requestId}),signal:AbortSignal.timeout(3000),keepalive:true}),authorization:(action,payload)=>request('/client-access/'+encodeURIComponent(pluginId)+(action==='list'?'':'/'+action),{method:action==='list'?'GET':'POST',headers:{'Content-Type':'application/json'},...(action==='list'?{}:{body:JSON.stringify(payload)})}),downloadFile:async fileId=>{
    ensure();if(typeof fileId!=='string'||!fileId)throw ownError('error.fileMissing','缺少文件标识');
    const response=await transport(()=>fetch(`/api/v1/files/${encodeURIComponent(fileId)}/download`,{headers:{Authorization:`Bearer ${selectedToken}`},signal}));
    if(!response.ok)throw Object.assign(ownError(response.status===404?'error.fileDenied':'error.download',response.status===404?'文件不存在或无权访问':'下载失败，请稍后重试'),{httpStatus:response.status});
    const blob=await response.blob();ensure();return blob;
   }});
  if(resourceId!==undefined){await client.resource.configuration();ensure();}
  const perms=identity.permissions||[],admin=(!ui.front&&!!ui.admin)||(new URLSearchParams(location.search).get('view')==='admin')||perms.includes('memory.manage_platform')||perms.includes('memory.manage_tenant');
  const viewState=createProfessionalClient.ui?.createViewState(element);if(viewState)mounts.push(viewState);
  const mount=module[admin?ui.admin:ui.front];if(typeof mount!=='function')throw ownError('page.mountMissing','插件未提供当前页面');
  let localization;
  if(localeHost){const capability=localeHost.capability(ensure,signal);localization=Object.freeze(Object.fromEntries(['version','getLocale','getDirection','t','formatNumber','formatDate','subscribeLocale'].map(name=>[name,capability[name]])));}
  const presentation=localization&&localeTools?.createDevelopmentSourcePresentation?localeTools.combinePresentations(undefined,
   localeTools.createDevelopmentSourcePresentation({request,localization,readIdentity:()=>token()?JSON.stringify([token(),account()]):'',ensureCurrent:ensure,signal})):undefined;
  mounts.push(mount(element,{client,http:{request:(path,options)=>{if(typeof path!=='string'||!path.startsWith('/'))throw ownError('page.pathInvalid','声明式路径无效');return client.http.request(path,options)},response:client.http.response},files:client.files,...(localization?{ui:Object.freeze({localization,...(presentation?{presentation}:{}),getSdkErrorMessage(error){try{ensure();return getSdkErrorMessage(error)}catch{return null}}})}:{}),onOpenWorkbench:ui.front?async()=>{ensure();if(mounts.some(m=>m?.beforeLeave))for(const m of mounts)if(m?.beforeLeave&&!await m.beforeLeave())return;ensure();const target=new URL(location.href);target.searchParams.delete('view');location.assign(target.href)}:undefined,...(resourceId!==undefined?{resource:{id:resourceId}}:{}),preserveView:viewState?.render,identity,isCurrent:current,confirm:async options=>{ensure();const value=options.message===null||options.message===undefined||options.message===''?options.title:options.message;const accepted=window.confirm(resolveMessage(localization,value));ensure();return accepted},view:admin?'admin':'front',methodId,onDirtyChange:value=>{if(current())dirty=value===true;},confirmDiscard}));
 }catch(error){if(current())showError(error,providerNamespace);}
}
window.addEventListener('storage',event=>{if(event.key===null||['dsh_token','dsh_account'].includes(event.key)){currentToken=token();currentAccount=account();start();}});
start();
