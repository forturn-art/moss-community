/** Resource UI assembly only: a missing declaration must never select legacy business. */
import {useEffect, useRef, useState, type ReactNode} from 'react'
import {getAccount, getToken} from './auth'
import {HostedPluginSurface} from './hosted-plugin-surface'
import {PluginReadiness} from './plugin-readiness'

type Props = {pluginId: string; pluginMeta?: any; resourceId?: string; resourceScope?: 'selected'|'declared'; view: 'front'|'admin'; request: (url:string, init?:RequestInit)=>Promise<any>; onDirtyChange?: (dirty:boolean)=>void; children: ReactNode|((meta:any)=>ReactNode)}
export function DeclaredResourceSurface({pluginId, pluginMeta, resourceId, resourceScope='selected', view, request, onDirtyChange, children}: Props) {
  const identity=()=>JSON.stringify([getToken(),getAccount()?.id,getAccount()?.tenant_id])
  const owner=useRef(identity()).current
  const [identityChanged,setIdentityChanged]=useState(false)
  useEffect(()=>{
    const changed=()=>{if(identity()!==owner)setIdentityChanged(true)}
    window.addEventListener('storage',changed)
    return()=>window.removeEventListener('storage',changed)
  },[owner])
  const [retry,setRetry]=useState(0)
  const [receipt,setReceipt]=useState<{id:string;retry:number;meta?:any;error?:string}|null>(null)
  const supplied=retry===0 && pluginMeta?.plugin_type===pluginId ? pluginMeta : undefined
  useEffect(()=>{
    if(supplied||identityChanged)return
    let alive=true;const controller=new AbortController()
    const changed=()=>{if(identity()!==owner){controller.abort();setReceipt({id:pluginId,retry,error:'账号已变化，请重新进入插件。'})}}
    window.addEventListener('storage',changed)
    const load=async()=>{
      if(identity()!==owner){changed();return}
      try {
        const list=await request('/api/v1/plugins/discover',{signal:controller.signal})
        const meta=Array.isArray(list)?list.find(p=>p.plugin_type===pluginId):undefined
        if(!meta)throw Error('missing_declaration')
        if(alive&&identity()===owner)setReceipt({id:pluginId,retry,meta})
      } catch(error:any) {
        if(alive&&identity()===owner&&error?.name!=='AbortError')setReceipt({id:pluginId,retry,error:'无法读取插件声明，请重试；已保存内容不受影响。'})
      }
    }
    void load()
    return()=>{alive=false;controller.abort();window.removeEventListener('storage',changed)}
  },[pluginId,supplied,retry,request,owner,identityChanged])
  if(identityChanged||identity()!==owner)return <p role="status">账号已变化，请重新进入插件。</p>
  const observed=receipt?.id===pluginId&&receipt.retry===retry?receipt:undefined
  const meta=supplied||observed?.meta
  if(!meta)return <div><p role="status">{observed?.error||'正在读取插件声明…'}</p>{observed?.error&&<button className="btn sm" onClick={()=>setRetry(n=>n+1)}>重新读取插件声明</button>}</div>
  const ui=meta.hosting?.ui
  if(ui!=null){
    if(typeof ui[view]!=='string'||!ui[view].trim())return <div><p role="status">插件未声明此专业入口，请在治理中核对。</p><button className="btn sm" onClick={()=>setRetry(n=>n+1)}>重新读取插件声明</button></div>
    return <HostedPluginSurface pluginId={pluginId} resourceId={resourceScope==='selected'||meta.hosting?.governance?.selected_resource_ui===true?resourceId:undefined} view={view} embedded onDirtyChange={onDirtyChange}/>
  }
  return <PluginReadiness pluginId={pluginId} enabled={!!meta.hosting?.entrypoint} request={request}>{typeof children==='function'?children(meta):children}</PluginReadiness>
}
