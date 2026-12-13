import {createProfessionalClient,uploadRequest,readCallResponse} from './_api-client.js';
import * as workspaceControls from '/workspace-ui/resource-controls.js';
createProfessionalClient.ui?.installUiInteraction(document);
// Product companion page; the application owns login and the trusted execution identity.
const element=document.querySelector('#plugin');
const token=()=>localStorage.getItem('dsh_token')||'';
const account=()=>localStorage.getItem('dsh_account')||'';
let mounts=[],generation=0,currentToken=token(),currentAccount=account(),dirty=false,controller=null;
const confirmDiscard=()=>Promise.resolve(window.confirm('当前内容尚未保存，确定放弃修改？'));
window.addEventListener('pagehide',()=>controller?.abort());
window.addEventListener('beforeunload',event=>{if(dirty){event.preventDefault();event.returnValue='';}});
function requestLogin(){
 const path=document.querySelector('meta[name="dsh-login-path"]')?.content;
 if(typeof path!=='string'||!path.startsWith('/')||path.startsWith('//'))return;
 const target=new URL(path,location.origin);
 if(target.origin!==location.origin)return;
 target.searchParams.set('return_to',location.pathname+location.search);
 location.assign(target.href);
}
async function start(){
 const active=++generation,selectedToken=currentToken,selectedAccount=currentAccount;
 controller?.abort();controller=new AbortController();const signal=controller.signal;
 mounts.forEach(m=>m?.destroy?.());mounts=[];dirty=false;element.replaceChildren();
 const current=()=>!signal.aborted&&active===generation&&selectedToken===token()&&selectedAccount===account();
 const ensure=()=>{if(!current())throw Error('账号或插件已变化，请重新进入。');};
 async function call(name,payload,options={}){
  ensure();const response=await fetch(new URL(name,location.href),{method:payload?'POST':'GET',signal:options.readOnly===true?options.signal:options.signal?AbortSignal.any([signal,options.signal]):signal,headers:{Authorization:`Bearer ${selectedToken}`,...(payload?{'Content-Type':'application/json'}:{}),...(options.requestId?{'X-DSH-Request-ID':options.requestId}:{}),...(typeof options.onEvent==='function'?{Accept:'application/x-ndjson'}:{}),...(options.usageKind==='test'?{'X-DSH-Usage-Kind':'test'}:{})},...(payload?{body:JSON.stringify(payload)}:{}),cache:'no-store'});
  if(response.status===401)requestLogin();
  if(!response.ok)throw Error(response.status===401?'请先在数字员工中登录，再打开插件。':`插件请求失败（HTTP ${response.status}），请核对权限或运行状态。`);
  const body=await readCallResponse(response,{onEvent:options.onEvent,ensureCurrent:ensure,signal:options.signal});ensure();return body;
 }
 try{
  const params=new URLSearchParams(location.search), methodId=params.get('method'), view=params.get('view')==='admin'?'admin':'front';
  const resources=params.getAll('resource_id');
  if(resources.length>1||(resources.length===1&&!resources[0].trim()))throw Error('资源标识无效，请从明确的已发布资源入口打开。');
  const resourceId=resources.length===1?resources[0]:undefined;
  const {identity,ui}=await call(methodId?'methods/'+encodeURIComponent(methodId)+'/views/'+view+'/identity':'identity');
  if(typeof ui?.module!=='string'||!/^assets\/[\w.-]+\.js$/.test(ui.module))throw Error('插件页面声明无效');
  const module=await import(new URL(ui.module,location.href));ensure();
  const request=async(path,options={})=>{ensure();const {responseType,readOnly,onUploadProgress,...init}=options;const headers=new Headers(init.headers);headers.set('Authorization','Bearer '+selectedToken);const response=await (onUploadProgress?uploadRequest:fetch)('/api/v1'+path,{...(onUploadProgress?{onUploadProgress}:{}),...init,headers,signal:readOnly===true?init.signal:init.signal?AbortSignal.any([signal,init.signal]):signal,cache:'no-store'});if(response.status===401)requestLogin();if(!response.ok){const failure=await response.json().catch(()=>({}));ensure();throw Error(typeof failure?.detail==='string'?failure.detail:'请求失败（HTTP '+response.status+'）');}const body=responseType==='blob'?await response.blob():await response.json();ensure();return body;};
  const pluginId=decodeURIComponent(location.pathname.split('/').at(-2));
  const targets=pluginId==='development-assets'?params.getAll('interface_id'):[];
  const initialInterface=targets.length?{id:targets.length===1&&/^(?:platform-sdk:|plugin:[\w.-]+:)[\w.-]+$/.test(targets[0])&&targets[0].length<=200?targets[0]:''}:undefined;
  const client=createProfessionalClient({pluginId,resourceId,identity,request,call,httpRoutes:ui.http_routes,ensureCurrent:ensure,fetchResponse:(path,init)=>{ensure();const headers=new Headers(init.headers);headers.set('Authorization','Bearer '+selectedToken);return fetch('/api/v1'+path,{...init,headers,redirect:'error'})},fileBlob:(fileId,options)=>request(`/files/${encodeURIComponent(fileId)}/${options.kind}`,{signal:options.signal,responseType:"blob",redirect:"error"}),lifecycleSignal:signal,
   cancelCall:requestId=>fetch(new URL('cancel',location.href),{method:'POST',headers:{Authorization:'Bearer '+selectedToken,'Content-Type':'application/json'},body:JSON.stringify({request_id:requestId}),signal:AbortSignal.timeout(3000),keepalive:true}),authorization:(action,payload)=>request('/client-access/'+encodeURIComponent(pluginId)+(action==='list'?'':'/'+action),{method:action==='list'?'GET':'POST',headers:{'Content-Type':'application/json'},...(action==='list'?{}:{body:JSON.stringify(payload)})}),downloadFile:async fileId=>{
   ensure();if(typeof fileId!=='string'||!fileId)throw Error('缺少文件标识');
   const response=await fetch(`/api/v1/files/${encodeURIComponent(fileId)}/download`,{headers:{Authorization:`Bearer ${selectedToken}`},signal});
   if(!response.ok)throw Error(response.status===404?'文件不存在或无权访问':'下载失败，请稍后重试');
   const blob=await response.blob();ensure();return blob;
  }});
  if(resourceId!==undefined){await client.resource.configuration();ensure();}
  const perms=identity.permissions||[],admin=(!ui.front&&!!ui.admin)||(new URLSearchParams(location.search).get('view')==='admin')||perms.includes('memory.manage_platform')||perms.includes('memory.manage_tenant');
  const viewState=createProfessionalClient.ui?.createViewState(element);if(viewState)mounts.push(viewState);
  const mount=module[admin?ui.admin:ui.front];if(typeof mount!=='function')throw Error('插件未提供当前页面');
  const controls=pluginId==='resource-library'?{...workspaceControls,
   mountFilePreview:workspaceControls.bindFilePreview({request,ensureCurrent:ensure,signal}),
   ...workspaceControls.bindFileSharing({request,ensureCurrent:ensure,signal})}:workspaceControls;
  mounts.push(mount(element,{client,ui:controls,http:{request:(path,options)=>{if(typeof path!=='string'||!path.startsWith('/'))throw Error('声明式路径无效');return client.http.request(path,options)},response:client.http.response},files:client.files,onOpenWorkbench:ui.front?async()=>{ensure();if(mounts.some(m=>m?.beforeLeave))for(const m of mounts)if(m?.beforeLeave&&!await m.beforeLeave())return;ensure();const target=new URL(location.href);target.searchParams.delete('view');location.assign(target.href)}:undefined,...(resourceId!==undefined?{resource:{id:resourceId}}:{}),...(initialInterface?{initialInterface}:{}),preserveView:viewState?.render,identity,isCurrent:current,confirm:async options=>{ensure();const accepted=window.confirm(options.message||options.title);ensure();return accepted},view:admin?'admin':'front',methodId,onDirtyChange:value=>{if(current())dirty=value===true;},confirmDiscard}));
 }catch(error){if(current())element.textContent=error.message;}
}
window.addEventListener('storage',event=>{if(event.key===null||['dsh_token','dsh_account'].includes(event.key)){currentToken=token();currentAccount=account();start();}});
start();
