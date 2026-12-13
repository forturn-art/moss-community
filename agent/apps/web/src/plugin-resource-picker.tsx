import {useCallback, useEffect, useRef, useState, type ReactNode} from 'react'
import {createPortal} from 'react-dom'

export type PickerOptions={provider:string;mode:'file'|'folder';initialFolderId?:string|null;extensions?:string[]}
export type PickerResource={kind:'file'|'folder';id:string|null;name:string;folder_id?:string|null;version?:string|number}
type ProviderRender=(provider:string,context:Record<string,unknown>,onChange:(value:Record<string,unknown>)=>void,onUnavailable:()=>void)=>ReactNode

export function validatePickerOptions(value:unknown):PickerOptions {
  if(!value||typeof value!=='object'||Array.isArray(value))throw Error('资源选择参数无效')
  const p=value as Record<string,unknown>
  if(Object.keys(p).some(k=>!['provider','mode','initialFolderId','extensions'].includes(k))
    ||typeof p.provider!=='string'||! /^[a-z][a-z0-9-]{0,99}$/.test(p.provider)
    ||!['file','folder'].includes(String(p.mode)))throw Error('资源选择参数无效')
  if(p.initialFolderId!==undefined&&p.initialFolderId!==null&&(typeof p.initialFolderId!=='string'||!p.initialFolderId||p.initialFolderId.length>200))throw Error('目录引用无效')
  if(p.extensions!==undefined&&(!Array.isArray(p.extensions)||p.extensions.length>20||p.extensions.some(x=>typeof x!=='string'||!/^\.?[a-z0-9]{1,16}$/i.test(x))))throw Error('文件类型筛选无效')
  return {provider:p.provider,mode:p.mode as PickerOptions['mode'],
    ...(p.initialFolderId!==undefined?{initialFolderId:p.initialFolderId as string|null}:{}),
    ...(p.extensions!==undefined?{extensions:(p.extensions as string[]).map(x=>x.toLowerCase().replace(/^\./,''))}:{})}
}

export function readPickerReply(value:unknown,id:string,mode:PickerOptions['mode']):PickerResource|null|undefined {
  const s=(value as any)?.selection
  if(s?.v!==1||s.request_id!==id)return undefined
  if(s.status==='cancelled')return null
  const r=s.resource
  if(s.status!=='selected'||r?.kind!==mode||typeof r.name!=='string'||!r.name||r.name.length>1000)return undefined
  if(!(mode==='folder'&&r.id===null)&&(typeof r.id!=='string'||!r.id||r.id.length>200))return undefined
  if(r.version!==undefined&&!(typeof r.version==='string'&&r.version.length>0&&r.version.length<=300||typeof r.version==='number'&&Number.isSafeInteger(r.version)&&r.version>0))return undefined
  if(r.folder_id!==undefined&&r.folder_id!==null&&(typeof r.folder_id!=='string'||r.folder_id.length>200))return undefined
  return {kind:mode,id:r.id,name:r.name,...(r.folder_id!==undefined?{folder_id:r.folder_id}:{}),...(r.version!==undefined?{version:r.version}:{})}
}

function PickerDialog({children,cancel}:{children:ReactNode;cancel:()=>void}) {
  const panel=useRef<HTMLDivElement>(null)
  useEffect(()=>{panel.current?.focus()},[])
  return <div style={{position:'fixed',inset:0,zIndex:2000,background:'rgb(0 0 0 / .35)',display:'grid',placeItems:'center',padding:16}}
    onMouseDown={e=>{if(e.target===e.currentTarget)cancel()}}>
    <div ref={panel} role="dialog" aria-modal="true" aria-label="选择资源" tabIndex={-1}
      style={{width:'min(1200px,100%)',height:'min(900px,90dvh)',background:'var(--bg,#fff)',color:'var(--ink,#202b3d)',borderRadius:12,display:'flex',flexDirection:'column',overflow:'hidden'}}
      onKeyDown={e=>{
        if(e.key==='Escape'){e.preventDefault();e.stopPropagation();cancel()}
        if(e.key==='Tab'){
          const targets=Array.from(panel.current?.querySelectorAll<HTMLElement>('button:not(:disabled),a[href],input:not(:disabled),select:not(:disabled),textarea:not(:disabled),[tabindex="0"]')||[]).filter(x=>x.getClientRects().length)
          const first=targets[0],last=targets[targets.length-1]
          if(!first){e.preventDefault();panel.current?.focus()}
          else if(e.shiftKey&&(document.activeElement===first||document.activeElement===panel.current)){e.preventDefault();last?.focus()}
          else if(!e.shiftKey&&(document.activeElement===last||document.activeElement===panel.current)){e.preventDefault();first.focus()}
        }
      }}>
      <div style={{display:'flex',justifyContent:'flex-end',padding:'8px 12px',borderBottom:'1px solid var(--line,#e6eaf0)'}}><button className="btn sm" onClick={cancel} aria-label="关闭资源选择">关闭</button></div>
      <div style={{flex:1,minHeight:0,overflow:'auto'}}>{children}</div>
    </div>
  </div>
}

type Session={options:PickerOptions;id:string;context:Record<string,unknown>;finish:(result:PickerResource|null,error?:Error,paint?:boolean)=>void}

export function useResourcePicker() {
  const active=useRef<Session|null>(null)
  const [session,setSession]=useState<Session|null>(null)
  useEffect(()=>()=>{active.current?.finish(null,new DOMException('调用页面已离开','AbortError'),false)},[])
  const open=useCallback((input:unknown,signal:AbortSignal):Promise<PickerResource|null>=>{
    const options=validatePickerOptions(input)
    if(signal.aborted)return Promise.reject(new DOMException('调用页面已离开','AbortError'))
    if(active.current)return Promise.reject(Error('已有资源选择窗口，请先完成或关闭'))
    const focus=document.activeElement instanceof HTMLElement?document.activeElement:null
    return new Promise((resolve,reject)=>{
      const id=crypto.randomUUID()
      const abort=()=>state.finish(null,new DOMException('调用页面已离开','AbortError'))
      const state:Session={options,id,context:{personalSpace:true,selection:{v:1,request_id:id,mode:options.mode,...(options.extensions?{extensions:options.extensions}:{}),...(options.initialFolderId!==undefined?{folder:options.initialFolderId}:{})}},
        finish(result,error,paint=true){
          if(active.current!==state)return
          active.current=null;signal.removeEventListener('abort',abort)
          if(paint)setSession(null)
          if(!signal.aborted&&focus?.isConnected)queueMicrotask(()=>focus?.focus({preventScroll:true}))
          if(error)reject(error);else resolve(result)
        }}
      active.current=state;signal.addEventListener('abort',abort,{once:true});setSession(state)
    })
  },[])
  const render=(provider:ProviderRender)=>session?createPortal(<PickerDialog cancel={()=>session.finish(null)}>
    {provider(session.options.provider,session.context,value=>{
      const answer=readPickerReply(value,session.id,session.options.mode)
      if(answer!==undefined)session.finish(answer)
    },()=>session.finish(null,Error('资源提供方不可用或无权访问')))}
  </PickerDialog>,document.body):null
  return {open,render}
}
