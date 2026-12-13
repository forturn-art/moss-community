import {useEffect,useRef,useState,type ReactNode} from 'react'
import {getAccount,getToken,hasPermission} from './auth'
import {useDialog} from './dialog'
import {resolveFormalConfiguration,type FormalResolution} from './formal-resource-configuration-policy'
import {useFormalConfigMessages} from './localization/useFormalConfigMessages'
import {localizationIdentity} from './localization/usePluginTextResources'
import type {PresentationContext} from './localization/presentation-metadata.mjs'
export const formalIdentity=()=>JSON.stringify([getToken(),getAccount()?.id,getAccount()?.tenant_id,getAccount()?.permissions])
export function FormalResourceConfiguration({plugin,request,renderResource,fallback}:{fallback?:ReactNode;plugin:any;request:(url:string,init?:RequestInit)=>Promise<any>;renderResource:(id:string,schema:Record<string,any>,initial:boolean,presentation?:PresentationContext)=>ReactNode}){
 const {t,message,blocked,failure}=useFormalConfigMessages()
 const presentation=useRef<PresentationContext|undefined>()
 const apply=(discovered:any,resources:any,identity:string)=>{
  const resolved=resolveFormalConfiguration(plugin,discovered,resources)
  const matches=Array.isArray(discovered)?discovered.filter(m=>m.plugin_type===plugin.id):[]
  presentation.current=matches.length===1?{owner:matches[0].plugin_type,identity,generation:matches[0].presentation_generation}:undefined
  return resolved
 }
 const owner=useRef(formalIdentity()),alive=useRef(true),generation=useRef(0),selectedId=useRef(''),{confirm}=useDialog()
 const [state,setState]=useState<FormalResolution>({kind:'loading'}),[busy,setBusy]=useState(false),[error,setError]=useState<unknown>(null),[invalid,setInvalid]=useState(false)
 selectedId.current=state.kind==='ready'?state.resource.id:''
 const current=()=>alive.current&&formalIdentity()===owner.current
 const load=async()=>{const run=++generation.current,identity=localizationIdentity();setState({kind:'loading'});try{const [discovered,resources]=await Promise.all([request('/api/v1/plugins/discover'),request('/api/v1/resources?include_archived=true')]);if(current()&&run===generation.current)setState(apply(discovered,resources,identity))}catch{if(current()&&run===generation.current)setState(resolveFormalConfiguration(plugin,null,null,'unreadable'))}}
 useEffect(()=>{alive.current=true;void load();const check=()=>{if(!current()){generation.current++;setInvalid(true);setState({kind:'blocked',reason:'identity_changed',message:'账号或权限已变化，请重新进入。'});setError('');setBusy(false)}};const changed=(event:Event)=>{if(current()&&(event as CustomEvent).detail===selectedId.current)void load()};const timer=window.setInterval(check,250);window.addEventListener('dsh:legacy-asset-changed',changed);window.addEventListener('storage',check);window.addEventListener('focus',check);return()=>{alive.current=false;generation.current++;window.clearInterval(timer);window.removeEventListener('dsh:legacy-asset-changed',changed);window.removeEventListener('storage',check);window.removeEventListener('focus',check)}},[])
 const create=async()=>{
  if(busy||!current()||invalid||state.kind!=='empty'||!hasPermission('platform:admin'))return
  setBusy(true);setError('')
  try{
   if(!await confirm({title:message('ui.create'),message:message('confirm.message'),okText:message('confirm.action')}))return
   if(!current()||!hasPermission('platform:admin'))return
   // Re-read the inventory after confirmation; never create from a stale zero.
   const identity=localizationIdentity()
   const [discovered,resources]=await Promise.all([request('/api/v1/plugins/discover'),request('/api/v1/resources?include_archived=true')])
   if(!current()||!hasPermission('platform:admin'))return
   const latest=apply(discovered,resources,identity)
   if(latest.kind!=='empty'){setState(latest);return}
   const config=Object.fromEntries(Object.entries(latest.schema||{}).filter(([,f])=>Object.prototype.hasOwnProperty.call(f,'default')).map(([k,f])=>[k,f.default]))
   await request('/api/v1/resources',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({spec:{name:plugin.name||plugin.label||plugin.id,description:'正式资源配置',plugin:plugin.id,config},status:'pending'})})
   if(current())await load()
  }catch(e){if(current()){setError(e);setState({kind:'blocked',reason:'create_failed',message:'建立草稿失败，请重新进入并核对资源；不会自动重试。'})}}
  finally{if(current())setBusy(false)}
 }
 if(invalid||!current())return <p role="alert">{t('ui.identity')}</p>
 if(state.kind==='hidden')return fallback||null
 if(state.kind==='loading')return <p role="status">{t('ui.loading')}</p>
 if(state.kind==='blocked')return <div role="alert">{blocked(state)}{state.resources?.map(r=><p key={r.id}>{r.id} · {r.archived?t('ui.archived'):t('ui.live')} · {(r.versions||[]).map((v:any)=>v.status).join('、')}</p>)}</div>
 if(state.kind==='empty')return <><p>{t('ui.empty')}</p>{!!error&&<p role="alert">{failure(error)}</p>}{hasPermission('platform:admin')&&<button className="btn" disabled={busy} onClick={()=>void create()}>{busy?t('ui.creating'):t('ui.create')}</button>}</>
 return <><p role="status">{state.initial?t('ui.initial'):t('ui.formal')}</p>{renderResource(state.resource.id,state.schema!,!!state.initial,presentation.current?.identity===localizationIdentity()?presentation.current:undefined)}</>
}
