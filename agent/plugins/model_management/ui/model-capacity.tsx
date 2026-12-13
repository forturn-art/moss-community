import {useModelCopy} from './model-copy'
import { useEffect, useRef, useState } from 'react'
import {useModelRequestScope,type ConfigEditState} from './conversation-runtime-config'
import { ErrorBanner } from '@dsh/ui-dom/react'

type Limits = { conversation_limit:number; model_limit:number; queue_limit:number; queue_seconds:number; request_seconds:number }
type Status = { revision?:number; saved:Limits; conversation:{limit:number;active:number;waiting:number}; model:{maxConcurrent:number;maxQueue:number;queueTimeoutMs:number;timeoutMs?:number;active:number;waiting:number}|null; applied:boolean; error:string|null }
const fields = [
  ['conversation_limit','同时运行的会话',1,64,'整轮任务名额 · 1–64'],
  ['model_limit','模型并发数量',1,64,'所有插件与会话共用 · 1–64'],
  ['queue_limit','等待队列容量',0,256,'0表示不排队 · 0–256'],
  ['queue_seconds','排队超时（秒）',1,300,'等待名额的最长时间 · 1–300'],
  ['request_seconds','默认请求超时（秒）',1,350,'包含排队与模型执行 · 1–350'],
] as const

export function ModelCapacityPanel({request,onEditState,active=true}:{active?:boolean;request:(url:string,init?:RequestInit)=>Promise<unknown>;onEditState?:(value:ConfigEditState)=>void}) {
 const copy = useModelCopy()
  const lifetime=useModelRequestScope(request)
  const [stored,setStored]=useState<{scope:object;status:Status;draft:Limits;revision?:number}|null>(null)
  const [ui,setUi]=useState<{scope:object;error:string;notice:string;saving:boolean}>({scope:lifetime.scope,error:'',notice:'',saving:false})
  const lock=useRef(false), owned=stored?.scope===lifetime.scope?stored:null
  const status=owned?.status||null,draft=owned?.draft||null
  const {error,notice,saving}=ui.scope===lifetime.scope?ui:{error:'',notice:'',saving:false}
  const setError=(error:string)=>{if(lifetime.current())setUi(previous=>({...previous,scope:lifetime.scope,error}))}
  const setNotice=(notice:string)=>{if(lifetime.current())setUi(previous=>({...previous,scope:lifetime.scope,notice}))}
  const setDraft=(draft:Limits)=>{if(lifetime.current())setStored(previous=>previous?.scope===lifetime.scope?{...previous,draft}:previous)}
  const dirty=!!status&&!!draft&&fields.some(([key])=>draft[key]!==status.saved[key])
  useEffect(()=>{onEditState?.({dirty,busy:saving});return()=>onEditState?.({dirty:false,busy:false})},[dirty,saving,onEditState])
  useEffect(()=>{lock.current=false},[lifetime.scope])
  useEffect(()=>{
    if(!active)return
    let disposed=false,pending=false,controller:AbortController|null=null
    const refresh=async()=>{
      if(disposed||pending||lock.current||!lifetime.current())return
      pending=true;controller=new AbortController()
      const task=lifetime.begin()
      try{
        const value=await task.request('/api/v1/settings/model/capacity',{signal:controller.signal}) as Status
        if(!disposed&&task.current()){
          setStored(previous=>previous?.scope===lifetime.scope?{...previous,status:value}:{scope:lifetime.scope,status:value,draft:value.saved,revision:value.revision})
          setError('')
        }
      }catch(error){if(!disposed&&task.current())setError(String(error))}
      finally{pending=false;controller=null}
    }
    void refresh()
    const timer=setInterval(()=>void refresh(),5000)
    return()=>{disposed=true;clearInterval(timer);controller?.abort()}
  },[lifetime.scope,active])
  const save=async()=>{if(!draft||!owned||!lifetime.current()||lock.current)return;lock.current=true;const task=lifetime.begin();setUi({scope:lifetime.scope,error:'',notice:'',saving:true})
    try{await task.request('/api/v1/settings/model/capacity',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({...draft,expected_revision:owned.revision})});const value=await task.request('/api/v1/settings/model/capacity') as Status;if(!fields.every(([key])=>draft[key]===value.saved[key]))throw Error(copy("保存已提交但读回不一致，草稿保留"));if(task.current()){setStored({scope:lifetime.scope,status:value,draft:value.saved,revision:value.revision});setNotice(value.applied?copy("容量已保存、读回并确认生效"):copy("配置已保存并读回，模型容量尚未确认生效"))}}catch(error){if(task.current())setError(String(error))}finally{if(task.current()){lock.current=false;setUi(previous=>({...previous,saving:false}))}}
  }
  return <section className="card model-capacity-panel" style={{marginTop:10}} aria-label={copy("模型并发与超时")}>
    <div style={{display:'flex',flexWrap:'wrap',alignItems:'center',justifyContent:'space-between',gap:12}}><h3 style={{margin:0,fontSize:15}}>{copy("模型并发与超时")}</h3><span className="muted" style={{fontSize:12}}>{copy("全站共享 · 每5秒更新")}</span></div>
    <p className="muted" style={{fontSize:12.5,margin:'8px 0'}}>{copy("所有员工和插件共用此容量。一次业务可能分段调用多个模型请求；满额后进入等待队列。")}</p>
    {error&&<ErrorBanner>{error}</ErrorBanner>}
    {notice&&<div className="asset-notice" role="status">{notice}</div>}
    {status&&<div style={{display:'flex',flexWrap:'wrap',gap:16,margin:'10px 0',fontSize:13}}>
      <span>{copy("会话 ")}<b>{status.conversation.active}/{status.conversation.limit}</b>{copy(" · 等待 ")}{status.conversation.waiting}</span>
      <span>{copy("模型 ")}<b>{status.model?`${status.model.active}/${status.model.maxConcurrent}`:copy("状态不可读")}</b>{status.model&&copy(" · 等待 {{count}}", {count: status.model.waiting})}</span>
      <span className="muted">{status.applied?copy("已生效"):copy("模型容量待确认")}</span>
    </div>}
    {status?.model&&<p className="muted" style={{fontSize:12,margin:'8px 0 14px'}}>{copy("实际生效：队列 ")}{status.model.maxQueue}{copy(" · 排队 ")}{status.model.queueTimeoutMs/1000}{copy(" 秒 · 默认请求 ")}{status.model.timeoutMs===undefined?copy("尚未确认"):copy("{{seconds}} 秒", {seconds: status.model.timeoutMs/1000})}</p>}
    {status?.error&&<p className="muted" role="status">{status.error}</p>}
    {status&&typeof status.revision!=='number'&&<p className="muted">{copy("当前服务未提供容量版本，编辑暂不可保存，请加载同版服务。")}</p>}{draft&&<><div style={{display:'grid',gridTemplateColumns:'repeat(auto-fit, minmax(min(100%, 180px), 1fr))',gap:12}}>
      {fields.map(([key,label,min,max,help])=><label key={key} style={{display:'grid',gap:5,fontSize:13}}>{copy(label)}<input className="cfg-input" type="number" min={min} max={max} step={1} disabled={saving} value={Number.isNaN(draft[key])?'':draft[key]} onChange={e=>{setDraft({...draft,[key]:e.target.value===''?NaN:Number(e.target.value)});setNotice('')}}/><span className="muted" style={{fontSize:12}}>{copy(help)}</span></label>)}
    </div><p className="muted" style={{fontSize:12,margin:'12px 0'}}>{copy("调用方明确设置的请求预算优先，最长350秒；插件自身的较短等待也需同步调整。保存影响后续请求，不中断正在执行的请求。")}</p><div style={{display:'flex',justifyContent:'flex-end',marginTop:12}}><button className="btn primary" disabled={saving||!dirty||typeof owned?.revision!=='number'||fields.some(([key,,min,max])=>!Number.isInteger(draft[key])||draft[key]<min||draft[key]>max)} onClick={()=>void save()}>{saving?copy("保存中…"):copy("保存容量")}</button></div></>}
  </section>
}
