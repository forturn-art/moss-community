import {useLayoutEffect,useRef,useState,type RefObject,type KeyboardEvent,type PointerEvent} from 'react'
import './conversation-quick-scroll.css'

type Metrics={top:number;height:number;viewport:number;range:number;position:number}
const clamp=(value:number,min:number,max:number)=>Math.min(max,Math.max(min,value))

/** A local navigation rail over the existing message scroller; no history copy. */
export function ConversationQuickScroll({scrollRef,scrollId,scopeKey,onNavigate}:{
  scrollRef:RefObject<HTMLDivElement>;scrollId:string;scopeKey:string;onNavigate:(atBottom:boolean)=>void
}){
  const [metrics,setMetrics]=useState<Metrics>({top:0,height:0,viewport:0,range:0,position:0})
  const [dragging,setDragging]=useState(false)
  const [preview,setPreview]=useState<{text:string;y:number;position:number}|null>(null)
  const rail=useRef<HTMLDivElement>(null)
  const drag=useRef<{pointerId:number;offset:number}|null>(null)
  const navigate=useRef(onNavigate);navigate.current=onNavigate

  useLayoutEffect(()=>{
    const element=scrollRef.current
    if(!element)return
    let active=true,frame=0
    const measure=()=>{
      frame=0
      if(!active)return
      const inset=Math.max(12,parseFloat(getComputedStyle(element).paddingTop)||0)
      const range=Math.max(0,element.scrollHeight-element.clientHeight)
      const next={top:element.offsetTop+inset,height:Math.max(0,element.clientHeight-inset-12),viewport:element.clientHeight,range,position:clamp(element.scrollTop,0,range)}
      setMetrics(previous=>Object.keys(next).every(key=>next[key as keyof Metrics]===previous[key as keyof Metrics])?previous:next)
    }
    const schedule=()=>{if(active&&!frame)frame=requestAnimationFrame(measure)}
    const resize=new ResizeObserver(schedule)
    const observeContent=()=>{resize.disconnect();resize.observe(element);for(const child of element.children)resize.observe(child)}
    const mutations=new MutationObserver(records=>{
      if(!active)return
      if(records.some(record=>record.type==='childList'&&record.target===element))observeContent()
      schedule()
    })
    measure();observeContent()
    mutations.observe(element,{subtree:true,childList:true,characterData:true})
    element.addEventListener('scroll',schedule,{passive:true})
    element.addEventListener('load',schedule,true)
    return ()=>{
      active=false;cancelAnimationFrame(frame);resize.disconnect();mutations.disconnect()
      element.removeEventListener('scroll',schedule);element.removeEventListener('load',schedule,true)
      const pointer=drag.current;drag.current=null
      if(pointer&&rail.current?.hasPointerCapture(pointer.pointerId))rail.current.releasePointerCapture(pointer.pointerId)
    }
  },[scrollRef,scopeKey])

  if(metrics.range<=1||metrics.height<64)return null
  const thumbHeight=Math.min(metrics.height,Math.max(28,metrics.height*metrics.viewport/(metrics.viewport+metrics.range)))
  const thumbTop=(metrics.height-thumbHeight)*metrics.position/metrics.range
  const percent=Math.round(metrics.position/metrics.range*100)
  // Codex-style local ruler: one current marker and a subtle hover fan.
  const tickStep=10
  const tickCount=Math.max(1,Math.floor(metrics.height/tickStep))
  const activeTick=Math.round(metrics.position/metrics.range*(tickCount-1))
  const ticks=Array.from({length:tickCount},(_,index)=>({y:index*tickStep,active:index===activeTick}))
  const moveTo=(top:number)=>{
    const element=scrollRef.current
    if(!element)return
    const range=Math.max(0,element.scrollHeight-element.clientHeight)
    const position=clamp(top,0,range)
    // Report the manual intent before the next streamed message can auto-follow.
    navigate.current(range-position<=80)
    element.scrollTop=position
  }
  const seek=(clientY:number,offset:number)=>{
    const element=scrollRef.current,track=rail.current
    if(!element||!track)return
    const bounds=track.getBoundingClientRect()
    const height=Math.min(bounds.height,Math.max(28,bounds.height*element.clientHeight/element.scrollHeight))
    const travel=bounds.height-height
    moveTo(travel>0?(clientY-bounds.top-offset)/travel*(element.scrollHeight-element.clientHeight):0)
  }
  const pointerDown=(event:PointerEvent<HTMLDivElement>)=>{
    if(event.button!==0||event.isPrimary===false)return
    event.preventDefault();event.currentTarget.focus({preventScroll:true})
    const onThumb=(event.target as HTMLElement).closest('[data-quick-scroll-thumb]')
    const bounds=event.currentTarget.getBoundingClientRect()
    let offset=onThumb?event.clientY-bounds.top-thumbTop:thumbHeight/2
    if(!onThumb&&preview){
      // Keep the clicked message as the starting point of any subsequent drag.
      offset=event.clientY-bounds.top-(metrics.height-thumbHeight)*clamp(preview.position,0,metrics.range)/metrics.range
    }
    event.currentTarget.setPointerCapture(event.pointerId)
    drag.current={pointerId:event.pointerId,offset};setDragging(true)
    if(!onThumb){
      if(preview)moveTo(preview.position)
      else seek(event.clientY,offset)
    }
  }
  const pointerMove=(event:PointerEvent<HTMLDivElement>)=>{
    if(drag.current){
      if(drag.current.pointerId===event.pointerId)seek(event.clientY,drag.current.offset)
      return
    }
    if(event.pointerType==='touch')return
    const element=scrollRef.current,track=rail.current
    if(!element||!track)return
    const y=clamp(event.clientY-track.getBoundingClientRect().top,0,metrics.height)
    const target=y/metrics.height*element.scrollHeight
    const scrollerTop=element.getBoundingClientRect().top
    // Read only the already-rendered message; never request or retain history.
    const messages=element.querySelectorAll<HTMLElement>('.user-bubble, [data-shell-overlay-message-id]')
    let nearest:{text:string;y:number;position:number}|null=null,distance=Infinity
    for(const message of messages){
      const position=message.getBoundingClientRect().top-scrollerTop+element.scrollTop
      const delta=Math.abs(position-target)
      if(delta>=distance)continue
      const text=(message.innerText||message.textContent||'').replace(/\s+/g,' ').trim().slice(0,180)
      if(!text)continue
      distance=delta;nearest={text,y,position}
    }
    setPreview(nearest)
  }
  const finish=(event:PointerEvent<HTMLDivElement>)=>{
    if(drag.current?.pointerId!==event.pointerId)return
    drag.current=null;setDragging(false);setPreview(null)
    if(event.currentTarget.hasPointerCapture(event.pointerId))event.currentTarget.releasePointerCapture(event.pointerId)
  }
  const keyboard=(event:KeyboardEvent<HTMLDivElement>)=>{
    if(event.key==='Escape'){setPreview(null);return}
    const element=scrollRef.current
    if(!element||event.altKey||event.metaKey)return
    const targets:Record<string,number>={ArrowUp:element.scrollTop-40,ArrowDown:element.scrollTop+40,PageUp:element.scrollTop-element.clientHeight*.9,PageDown:element.scrollTop+element.clientHeight*.9,Home:0,End:element.scrollHeight-element.clientHeight}
    if(!(event.key in targets))return
    event.preventDefault();moveTo(targets[event.key])
  }
  return <div ref={rail} className={`conversation-quick-scroll${dragging?' is-dragging':''}`} style={{top:metrics.top,height:metrics.height}}
    role="scrollbar" aria-label="对话快速滚动" aria-controls={scrollId} aria-orientation="vertical" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent} aria-valuetext={`${percent}%`} tabIndex={0}
    onPointerDown={pointerDown} onPointerMove={pointerMove} onPointerLeave={()=>{if(!drag.current)setPreview(null)}} onBlur={()=>setPreview(null)} onPointerUp={finish} onPointerCancel={finish} onLostPointerCapture={finish} onKeyDown={keyboard}>
    <span className="conversation-quick-scroll-ticks" aria-hidden="true">{ticks.map((tick,index)=>{
      const distance=preview?Math.abs(Math.round(preview.y/tickStep)-index):Infinity
      return <i key={index} className={`conversation-quick-scroll-tick${tick.active?' is-active':''}`} style={{top:tick.y,width:distance<3?22-distance*6:undefined}}/>
    })}</span>
    <span data-quick-scroll-thumb="true" className="conversation-quick-scroll-hitbox" style={{height:thumbHeight,transform:`translateY(${thumbTop}px)`}} aria-hidden="true"/>
    {preview&&!dragging&&<span role="tooltip" className="conversation-quick-scroll-preview" style={{top:clamp(preview.y,Math.min(56,metrics.height/2),Math.max(56,metrics.height-56)),maxHeight:metrics.height}}>{preview.text}</span>}
  </div>
}
