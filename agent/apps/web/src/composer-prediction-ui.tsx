import {useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type RefObject} from 'react'
import {ComposerPredictionController, type PredictionScope} from './composer-prediction'

type Source={conversationId:string;runId:string;owner:string}|null
export function useComposerPrediction(scope:PredictionScope,source:Source,request:(path:string,init:RequestInit)=>Promise<any>,base:string) {
  const [,refresh]=useState(0)
  const live=useRef({scope,request});live.current={scope,request}
  const ref=useRef<ComposerPredictionController|null>(null)
  if(!ref.current)ref.current=new ComposerPredictionController(
    (body,signal)=>live.current.request(`${base}/conversations/${encodeURIComponent(live.current.scope.conversationId!)}/composer-prediction`,
      {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal}),
    ()=>refresh(value=>value+1),
    (owner,run,event)=>{
      if(owner.owner!==live.current.scope.owner)return
      void live.current.request(`${base}/conversations/${encodeURIComponent(owner.conversationId!)}/composer-prediction/events`,
        {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({source_run_id:run,event})}).catch(()=>{})
    })
  const controller=ref.current
  const signature=JSON.stringify(scope)
  useEffect(()=>{controller.update(scope)},[controller,signature])
  useEffect(()=>{
    if(source && source.owner===scope.owner && source.conversationId===scope.conversationId)void controller.finish(source.runId)
  },[controller,source])
  useEffect(()=>()=>controller.dismiss(),[controller])
  useEffect(()=>{
    const discard=()=>controller.dismiss()
    window.addEventListener('conversation-shortcuts-changed',discard)
    window.addEventListener('storage',discard)
    return()=>{window.removeEventListener('conversation-shortcuts-changed',discard);window.removeEventListener('storage',discard)}
  },[controller])
  return controller
}

/** Fits the existing textarea, preserving its desktop/mobile layout and tab order. */
export function ComposerPredictionOverlay({textarea,text,mobile,onAccept}: {
  textarea:RefObject<HTMLTextAreaElement>;text:string;mobile:boolean;onAccept:()=>void
}) {
  const overlay=useRef<HTMLDivElement>(null)
  const [style,setStyle]=useState<CSSProperties>({visibility:'hidden'})
  useLayoutEffect(()=>{
    const input=textarea.current,node=overlay.current
    if(!input || !node)return
    const previousHeight=input.style.height
    const measure=()=>{
      const parent=node.offsetParent as HTMLElement|null
      if(!parent)return
      const a=input.getBoundingClientRect(),b=parent.getBoundingClientRect(),css=getComputedStyle(input)
      setStyle({left:a.left-b.left+parent.scrollLeft,top:a.top-b.top+parent.scrollTop,width:a.width,
        font:css.font,lineHeight:css.lineHeight,padding:css.padding,boxSizing:'border-box'})
    }
    measure()
    const observer=new ResizeObserver(measure);observer.observe(input)
    window.addEventListener('resize',measure)
    const frame=requestAnimationFrame(()=>{
      // The suggestion remains readable without becoming the textarea value.
      input.style.height=Math.min(160,Math.max(input.offsetHeight,node.scrollHeight))+'px';measure()
    })
    return()=>{cancelAnimationFrame(frame);observer.disconnect();window.removeEventListener('resize',measure);input.style.height=previousHeight}
  },[textarea,text])
  return <div ref={overlay} style={{...style,position:'absolute',zIndex:2,color:'var(--ink-3)',whiteSpace:'pre-wrap',overflowWrap:'anywhere',pointerEvents:mobile?'auto':'none'}}>
    {mobile ? <button type="button" onClick={onAccept} aria-label="将建议填入草稿" style={{border:0,padding:0,background:'none',font:'inherit',color:'inherit',textAlign:'left',lineHeight:'inherit'}}>{text}</button> : text}
    {!mobile && <button type="button" tabIndex={-1} onMouseDown={event=>event.preventDefault()}
      onClick={onAccept} aria-label="将建议填入草稿"
      style={{marginLeft:8,padding:'2px 0',border:0,background:'none',font:'inherit',fontSize:12,color:'inherit',cursor:'pointer',pointerEvents:'auto'}}>
      <kbd style={{border:'1px solid var(--border)',borderRadius:4,padding:'1px 4px'}}>Tab</kbd> 填入
    </button>}
  </div>
}
