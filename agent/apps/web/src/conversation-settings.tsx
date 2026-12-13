import { useEffect, useRef, useState, type ReactNode } from 'react'
import { PageHeading, ErrorBanner, AssetIcon } from '../../../packages/dsh-ui/react'
import { getAccount, getToken } from './auth'
import {HostedPluginSurface} from './hosted-plugin-surface'
import './conversation-settings.css'

type Asset = {asset_type:'capability'|'resource';asset_id:string;name:string;plugin?:string;category?:string;mount?:string;icon?:string;reason?:string;reason_code?:string;status?:string}
const messageOf = (e:unknown) => e instanceof Error ? e.message : String(e)
const identity = () => { const a=getAccount(); return {account:`${a?.tenant_id||''}:${a?.id||''}`,token:getToken()} }
const assetKey = (a:Asset) => `${a.asset_type}:${a.asset_id}`

export type DialogueTarget={tab:'settings'|'memory'}
const PERSONAL_CONTEXTS={settings:{section:'settings'},memory:{section:'memory'}} as const
/** The plugin owns personal forms and documents; the shell only selects its public section. */
export function MemoryPersonalPage({section}:{section:'settings'|'memory'}) {
  return <HostedPluginSurface pluginId="memory" view="front" embedded initialContext={PERSONAL_CONTEXTS[section]} draftScope={section}/>
}
/** Personal navigation is owned by the shell. Keep the existing plugin selection here. */
export function ConversationCenterHome({home,assets=[]}: {home:()=>ReactNode;assets?:{kind:string;sourceId:string;icon?:string}[]}) {
  const assetIcons=Object.fromEntries(assets.filter(a=>a.icon).map(a=>[`${a.kind}:${a.sourceId}`,a.icon!]))
  const [manager,setManager]=useState(false)
  useEffect(()=>{
    const open=(event:Event)=>{
      const detail=(event as CustomEvent).detail
      if(detail?.manager===true)setManager(true)
      else if(detail?.tab==='assets')setManager(false)
    }
    window.addEventListener('dsh:dialogue-management',open)
    return()=>window.removeEventListener('dsh:dialogue-management',open)
  },[])
  return <div className="dialogue-management"><div hidden={manager} className="asset-page-inner">
    <PageHeading><div><h2>对话管理</h2><p>选择对话可按需使用的插件。</p></div></PageHeading>
    <ConversationSettings view="assets" assetIcons={assetIcons}/>
  </div><div hidden={!manager}><button className="btn sm" onClick={()=>{setManager(false);window.dispatchEvent(new Event('dsh:open-board'))}}>返回工作台</button>{manager&&home()}</div></div>
}


/** Compatibility callers use the same public memory page; platform assets stay local. */
export function ConversationSettings({tabs,assetIcons={},view='settings'}: {tabs?:ReactNode;assetIcons?:Record<string,string>;view?:'assets'|'settings';onMemory?:()=>void}) {
  if(view==='settings')return <MemoryPersonalPage section="settings"/>
  return <ConversationAssets tabs={tabs} assetIcons={assetIcons}/>
}
function ConversationAssets({tabs,assetIcons}: {tabs?:ReactNode;assetIcons:Record<string,string>}) {
  const [owner]=useState(identity), active=useRef(true), assetLoadId=useRef(0)
  const [ownerError,setOwnerError]=useState('')
  const [unavailable,setUnavailable]=useState<Asset[]>([]), [foundation,setFoundation]=useState<Asset[]>([])
  const [assets,setAssets]=useState<Asset[]>([]), [mounts,setMounts]=useState<Set<string>>(new Set()), [assetReady,setAssetReady]=useState(false), [assetError,setAssetError]=useState(''), [mountBusy,setMountBusy]=useState('')
  const current = () => {
    const now=identity(), valid=active.current && owner.account===now.account && owner.token===now.token
    if(active.current&&!valid){setOwnerError('登录账号已变化。原草稿保留，请重新进入对话管理。')}
    return valid
  }
  const request = async (path:string,method='GET',body?:unknown,signal?:AbortSignal) => {
    if(!current())throw new Error('登录账号已变化，操作未提交')
    const response=await fetch('/api/v1'+path,{method,headers:{Authorization:`Bearer ${owner.token}`,...(body===undefined?{}:{'Content-Type':'application/json'})},...(body===undefined?{}:{body:JSON.stringify(body)}),signal})
    if(!current())throw new Error('登录账号已变化，迟到结果已忽略')
    if(!response.ok){const data=await response.json().catch(()=>null);const error=new Error(typeof data?.detail==='string'?data.detail:`请求失败（${response.status}）`) as Error&{status:number};error.status=response.status;throw error}
    return response
  }
  const loadAssets = async () => {
    const id=++assetLoadId.current;setAssetReady(false);setAssetError('')
    try {
      const [available,picked]=await Promise.all([request('/me/chat-assets?scope=selection').then(r=>r.json()),request('/me/asset-mounts').then(r=>r.json())])
      if(!current()||id!==assetLoadId.current)return
      if(!Array.isArray(available?.available)||!Array.isArray(picked?.mounted))throw new Error('可调用能力返回不完整')
      setAssets(available.available.filter((a:Asset)=>['capability','resource'].includes(a.asset_type)&&['chat','both'].includes(a.mount||'')))
      setUnavailable(available.unavailable||[]);setFoundation(available.foundation||[])
      setMounts(new Set(picked.mounted.map((a:Asset)=>assetKey(a))));setAssetReady(true)
    }catch(e){if(current()&&id===assetLoadId.current)setAssetError(messageOf(e))}
  }
  useEffect(()=>{
    active.current=true;void loadAssets()
    const refresh=(event:Event)=>{if((event as CustomEvent).detail?.source!=='conversation-settings'&&current())void loadAssets()}, authChanged=()=>{current()}
    window.addEventListener('conversation-shortcuts-changed',refresh);window.addEventListener('storage',authChanged)
    return()=>{active.current=false;assetLoadId.current++;window.removeEventListener('conversation-shortcuts-changed',refresh);window.removeEventListener('storage',authChanged)}
  },[])
  const toggleMount = async (asset:Asset) => {
    if(!assetReady||mountBusy||!current())return
    const key=assetKey(asset),removed=mounts.has(key);setMountBusy(key);setAssetError('')
    try {await request('/me/asset-mounts',removed?'DELETE':'POST',{asset_type:asset.asset_type,asset_id:asset.asset_id});if(!current())return;window.dispatchEvent(new CustomEvent('conversation-shortcuts-changed',{detail:{source:'conversation-settings'}}));await loadAssets()}
    catch(e){if(current())setAssetError(`设置未保存，原选择保留：${messageOf(e)}`)}finally{if(current())setMountBusy('')}
  }
  return <div className="conversation-settings dialogue-assets">
    {tabs}{ownerError&&<ErrorBanner>{ownerError}</ErrorBanner>}
    <div className="conversation-settings-layout"><div className="conversation-setting-sections">
        <section className="conversation-setting-section" aria-labelledby="conversation-assets-title"><div className="conversation-section-head"><div><h3 id="conversation-assets-title">个人可选插件</h3><p>管理个人默认选择，开关自动保存。下一轮按当前权限与插件状态装配，不改写正在执行的请求。</p></div><span className="muted">{assetReady?`已选 ${assets.filter(a=>mounts.has(assetKey(a))).length} / ${assets.length} 项`:'未读取'}</span></div>
          {assetError&&<ErrorBanner>{assetError} <button className="btn sm" disabled={!!ownerError||!!mountBusy} onClick={()=>void loadAssets()}>重试读取插件</button></ErrorBanner>}
          {!assetReady&&!assetError&&<p className="muted">正在读取可用插件…</p>}{assetReady&&assets.length===0&&<p className="muted">你目前没有可供对话使用的插件。</p>}
          <div className="conversation-assets">{assetReady&&assets.map(a=><label key={assetKey(a)} className="conversation-asset-row"><AssetIcon name={a.icon||assetIcons[assetKey(a)]||(a.asset_type==='resource'?'book':'box')}/><span className="conversation-asset-copy"><b>{a.name}</b><small>{a.category&&!a.category.startsWith('系统插件')?a.category:'按需调用'}</small></span><span className="switch"><input type="checkbox" role="switch" aria-label={`挂载${a.name}`} checked={mounts.has(assetKey(a))} disabled={!assetReady||!!mountBusy||!!ownerError} onChange={()=>void toggleMount(a)}/><span aria-hidden="true"/></span></label>)}</div>
          <p className="muted conversation-foundation">已选表示允许对话按需使用，不代表本轮已经调用。具体采用的工具及结果，请在对应对话中展开“查看过程”。工作台入口的添加与移除独立管理。</p>
          {assetReady&&<div className="conversation-supply"><h3>系统基础供给</h3><p className="muted">由平台按权限、配置和本轮材料提供；内部依赖随业务按需调用，不重复挂载，也不会随某个个人开关全局停用。</p><div className="conversation-assets">{foundation.map(a=><div className="conversation-asset-row" key={assetKey(a)}><span className="conversation-asset-copy"><b>{a.name}</b><small>{a.reason}</small></span><span className="muted">{a.status==='ready'?'供给就绪':'暂不可用'}</span></div>)}</div><button className="btn sm" onClick={()=>window.dispatchEvent(new CustomEvent('dsh:dialogue-management',{detail:{tab:'memory'}}))}>管理我的记忆</button></div>}
          {assetReady&&<div className="conversation-supply"><h3>暂不可用{unavailable.length>0?` · ${unavailable.length}`:''}</h3><p className="muted">仅列出你已获权的插件。原选择仍保留，恢复后按原选择生效；此处不能代替管理员启用插件或授予权限。</p>{unavailable.length===0?<p className="muted">暂无已获权但不可用的插件。</p>:<div className="conversation-assets">{unavailable.map(a=><div className="conversation-asset-row" key={assetKey(a)}><span className="conversation-asset-copy"><b>{a.name}</b><small>{a.reason}{mounts.has(assetKey(a))?' · 原选择已保留':''}</small></span>{mounts.has(assetKey(a))&&<button className="btn sm" disabled={!!mountBusy||!!ownerError} onClick={()=>void toggleMount(a)}>取消原选择</button>}</div>)}</div>}</div>}

        </section>
    </div></div>
  </div>
}
