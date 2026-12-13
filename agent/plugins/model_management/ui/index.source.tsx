import {createModelCopy,ModelCopyContext} from './model-copy'
import React,{useEffect,useMemo,useState,useSyncExternalStore} from 'react'
import {createRoot} from 'react-dom/client'
import {ErrorBanner} from '@dsh/ui-dom/react'
import assets from '@dsh/ui-dom/assets.css'
import professional from '@dsh/ui-dom/professional.css'
import modelsCss from './model-management-view.css'
import runtimeCss from './conversation-runtime-config.css'
import executionCss from './conversation-execution-modes.css'
import usageCss from './model-usage-summary.css'
import ownCss from './style.css'
import {createModelRequest,type ModelContext} from './request'
import {ModelCardsPanel,SpecialModelsPanel,ModelRulesPanel} from './model-management-view'
import {ConversationRuntimeConfigPanel,type ConfigEditState} from './conversation-runtime-config'
import {ModelCapacityPanel} from './model-capacity'
import {ModelUsageSummary} from './model-usage-summary'
const pages=[['models','模型'],['dialogue','对话'],['special','专用模型'],['usage','用量与费用']] as const
export function mountModelManagement(element:HTMLElement,context:ModelContext){
 let alive=true,dirty=false,busy=false
 const active={...context,isCurrent:()=>alive&&context.isCurrent()}
 const request=createModelRequest(active),platform=context.identity.permissions?.includes('platform:admin')===true
 const initial=pages.some(([id])=>id===context.initialContext?.page)?String(context.initialContext!.page):'models'
 const localization=context.ui?.localization
 const readEnglish=()=>/^en(?:-|$)/i.test(localization?.getLocale?.()?.effective_locale||'')
 const subscribe=(listener:()=>void)=>localization?.subscribeLocale?.(listener)??(()=>{})
 function App(){
  const english=useSyncExternalStore(subscribe,readEnglish)
  const copy=useMemo(()=>createModelCopy(english),[english])
  const [page,setPage]=useState(initial==='usage'&&!platform?'models':initial),[visited,setVisited]=useState(()=>new Set([initial]))
  const [edit,setEdit]=useState<Record<string,ConfigEditState>>({})
  const [actionHost,setActionHost]=useState<HTMLDivElement|null>(null)
  const dialogueElement=React.useRef<HTMLDivElement>(null)
  const routingJump=React.useRef(false)
  useEffect(()=>{
   if(page!=='dialogue'||!routingJump.current)return
   routingJump.current=false
   const heading=dialogueElement.current?.querySelector<HTMLElement>('#model-smart-routing-heading')
   heading?.focus({preventScroll:true})
   heading?.scrollIntoView({block:'nearest'})
  },[page])
  const callbacks=React.useRef<Record<string,(value:ConfigEditState)=>void>>({})
  const report=(name:string)=>callbacks.current[name]??(callbacks.current[name]=value=>setEdit(previous=>previous[name]?.dirty===value.dirty&&previous[name]?.busy===value.busy?previous:{...previous,[name]:value}))
  dirty=Object.values(edit).some(value=>value.dirty);busy=Object.values(edit).some(value=>value.busy)
  // A read can keep local controls busy without creating a draft for the host.
  useEffect(()=>{context.onDirtyChange?.(dirty);return()=>context.onDirtyChange?.(false)},[dirty])
  if(!context.identity.permissions?.some(permission=>permission==='platform:admin'||permission==='tenant:admin'))return <ErrorBanner>{copy("当前账号没有模型管理权限。")}</ErrorBanner>
  const choose=(id:string)=>{setVisited(previous=>new Set([...previous,id]));setPage(id)}
  const openRouting=()=>{routingJump.current=true;choose('dialogue')}
  const available=pages.filter(([id])=>id!=='usage'||platform)
  return <ModelCopyContext.Provider value={copy}><div className="system-configuration model-management-plugin"><div className="model-page-toolbar"><nav className="asset-tabs admin-secondary-tabs" role="tablist" aria-label={copy("模型与对话分项")} onKeyDown={event=>{if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();const n=available.findIndex(([id])=>id===page),next=event.key==='Home'?0:event.key==='End'?available.length-1:(n+(event.key==='ArrowRight'?1:available.length-1))%available.length;choose(available[next][0]);const navigation=event.currentTarget;requestAnimationFrame(()=>navigation.querySelector<HTMLButtonElement>('[aria-selected=true]')?.focus())}}>{available.map(([id,label])=><button key={id} role="tab" tabIndex={page===id?0:-1} aria-selected={page===id} onClick={()=>choose(id)}>{copy(label)}</button>)}</nav><div className="model-page-actions inline-actions" ref={setActionHost}/></div>
   <div hidden={page!=='models'}><ModelCardsPanel request={request} actionTarget={actionHost} active={page==='models'} onEditState={report('models')} onOpenRouting={openRouting}/></div>
   {visited.has('dialogue')&&<div ref={dialogueElement} hidden={page!=='dialogue'}><ModelRulesPanel request={request} onEditState={report('rules')}/><ConversationRuntimeConfigPanel request={request as never} unified onEditState={report('runtime')}/>{platform&&<ModelCapacityPanel request={request} active={page==='dialogue'} onEditState={report('capacity')}/>}</div>}
   {visited.has('special')&&<div hidden={page!=='special'}><SpecialModelsPanel request={request} actionTarget={actionHost} active={page==='special'} onEditState={report('special')}/></div>}
   {platform&&visited.has('usage')&&<div hidden={page!=='usage'}><ModelUsageSummary request={request} actionTarget={actionHost} onEditState={report('usage')} active={page==='usage'}/></div>}
  </div></ModelCopyContext.Provider>
 }
 const style=document.createElement('style');style.textContent=[assets,professional,modelsCss,runtimeCss,executionCss,usageCss,ownCss].join('\n')
 const content=document.createElement('div');content.className='dsh-professional-ui';element.replaceChildren(style,content)
 const root=createRoot(content);root.render(<App/>)
 return{beforeLeave:async()=>{
  const copy=createModelCopy(readEnglish())
  return !busy&&(!dirty||await context.confirm?.({title:copy("放弃修改"),message:copy("当前有未保存修改，确定离开？"),danger:true,okText:copy("放弃修改")})===true)
 },destroy(){if(!alive)return;alive=false;root.unmount();element.replaceChildren();context.onDirtyChange?.(false)}}
}
