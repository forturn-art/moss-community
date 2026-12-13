/** Fixed public capability adapter. This module never receives tokens or a raw transport. */
export type ModelContext={identity:{tenant_id?:string;account_id?:string;permissions?:string[]};isCurrent:()=>boolean;ui?:{localization?:{getLocale?:()=>{effective_locale?:string};subscribeLocale?:(listener:()=>void)=>()=>void};modelConfiguration?:{request:(resource:string,options:Record<string,unknown>)=>Promise<unknown>}};confirm?:(options:Record<string,unknown>)=>Promise<boolean>;onDirtyChange?:(dirty:boolean)=>void;initialContext?:Record<string,unknown>;initialDraft?:unknown}
export type ModelRequest=(url:string,init?:RequestInit)=>Promise<unknown>
const contexts=new WeakMap<ModelRequest,ModelContext>()
export const accountForRequest=(request:ModelRequest)=>{const identity=contexts.get(request)?.identity;return identity?{id:identity.account_id,tenant_id:identity.tenant_id,permissions:identity.permissions}:null}
export const currentRequest=(request:ModelRequest)=>contexts.get(request)?.isCurrent()===true
export function createModelRequest(context:ModelContext):ModelRequest{
 const request:ModelRequest=async(url,init={})=>{
  if(!context.isCurrent()||!context.identity.account_id||!context.identity.tenant_id)throw Error('账号或插件已变化，请重新进入')
  if(!context.ui?.modelConfiguration)throw Error('公开模型配置能力尚未接通')
  if(init.headers&&JSON.stringify(init.headers)!==JSON.stringify({'Content-Type':'application/json'}))throw Error('插件不能覆盖认证或请求策略')
  if(init.credentials||init.redirect||init.mode||init.cache)throw Error('插件不能覆盖认证或请求策略')
  if(!url.startsWith('/api/v1/')||url.includes('..')||url.includes('#')||url.includes('\\'))throw Error('未声明的模型配置资源')
  const [path,search='']=url.split('?'),query:Record<string,string|number>=Object.fromEntries(new URLSearchParams(search))
  if(query.tenant_id!==undefined&&query.tenant_id!==context.identity.tenant_id)throw Error('配置对象不属于当前租户')
  delete query.tenant_id
  const options:Record<string,unknown>={method:init.method||'GET',...(Object.keys(query).length?{query}:{}),...(init.signal?{signal:init.signal}:{})}
  if(!['GET','POST','PUT'].includes(String(options.method)))throw Error('未声明的模型配置操作')
  if(init.body!==undefined&&init.body!==null){if(typeof init.body!=='string')throw Error('模型配置只接受JSON命令');options.body=JSON.parse(init.body)}
  let resource:string|undefined
  const prefix='/api/v1/settings/model',suffix=path.startsWith(prefix)?path.slice(prefix.length):null
  const fixed:Record<string,string>={'':'settings','/catalog':'catalog','/connections':'connections','/entries':'entries','/ocr':'ocr','/asr':'asr','/special':'special','/verify':'verification','/receipts':'receipts','/usage':'usage','/costs':'costs','/prices':'prices','/capacity':'capacity'}
  if(suffix!==null)resource=fixed[suffix]
  let match
  if(suffix&&(match=/^\/entries\/([^/]+)$/.exec(suffix))){resource='entry-result';options.id=decodeURIComponent(match[1])}
  if(suffix&&(match=/^\/connections\/([^/]+)\/models$/.exec(suffix))){resource='connection-models';options.id=decodeURIComponent(match[1])}
  if(suffix&&(match=/^\/special\/([^/]+)(\/test)?$/.exec(suffix))){resource='special';options.id=decodeURIComponent(match[1]);if(match[2]&&options.method!=='POST')throw Error('专用模型测试仅接受POST')}
  if(path==='/api/v1/admin/conversation-runtime-config')resource='runtime'
  if(path==='/api/v1/settings/credentials')resource='credentials'
  if(path==='/api/v1/conversation-execution-modes')resource='execution-modes'
  if(path==='/api/v1/conversations'){resource='diagnostic-runs';options.query={...query,kind:'list'}}
  if((match=/^\/api\/v1\/(conversations|conversation-runs)\/([^/]+)$/.exec(path))){resource='diagnostic-runs';options.id=decodeURIComponent(match[2]);options.query={...query,kind:match[1]==='conversations'?'conversation':'run'}}
  if(!resource)throw Error('未声明的模型配置资源')
  // Platform administrators otherwise address the platform template, not this tenant.
  if(['settings','catalog','connections','entries','entry-result','connection-models','special','ocr','asr','verification','prices','runtime','credentials'].includes(resource))options.query={...query,tenant_id:context.identity.tenant_id}
  const value=await context.ui.modelConfiguration.request(resource,options)
  if(!context.isCurrent())throw Error('账号或插件已变化，旧结果不再采用')
  return value
 }
 contexts.set(request,context);return request
}
