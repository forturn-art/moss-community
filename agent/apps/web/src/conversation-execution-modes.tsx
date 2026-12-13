import {useShellMessages} from './localization/useShellMessages'
import {useEffect,useRef,useState} from 'react'
import {useModelRequestScope} from './conversation-runtime-config'
import './conversation-execution-modes.css'
import {getAccount} from './auth'
import {readUiPreference,writeUiPreference} from './ui-preferences'
export type ExecutionModeId = 'general'|'workflow'|'expert'|'dsh_native'
export type ExecutionMode = {id:ExecutionModeId;label:string;description:string;enabled:boolean;available:boolean;reason:string}
export type ExecutionCatalog = {modes:ExecutionMode[];default_mode:ExecutionModeId;selected_mode:ExecutionModeId;config_revision:number;selection_revision:number;effective_from:string}
type Request = (url:string,init?:RequestInit)=>Promise<unknown>
const endpoint='/api/v1/conversation-execution-modes'
const nativeMode:ExecutionModeId='dsh_native'
const nativeReady=(catalog:ExecutionCatalog)=>catalog.modes.some(mode=>mode.id===nativeMode&&mode.enabled&&mode.available)
// Only the trusted creation callback may initialize a newly returned conversation.
export async function initializeConversationChoices(request:Request,cid:string,account:ReturnType<typeof getAccount>,current:()=>boolean) {
  if(!current())return
  const model=readUiPreference(account,'conversation_model')
  const saved=writeUiPreference({...account,conversation_id:cid},'conversation_model',model)
  if(!saved.ok)throw new Error(saved.error)
  const mode=readUiPreference(account,'conversation_execution_mode')
  if(mode!==nativeMode||!current())return
  const catalog=await request(`${endpoint}?conversation_id=${encodeURIComponent(cid)}`) as ExecutionCatalog
  if(!current())return
  if(!nativeReady(catalog))throw new Error('对话服务当前不可用，请稍后重试。')
  if(catalog.selected_mode!==mode)await request(`/api/v1/conversations/${encodeURIComponent(cid)}/execution-mode`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({execution_mode:mode,expected_revision:catalog.selection_revision})})
}

export function useConversationExecutionMode(request:Request,conversationId:string|null) {
  const text = useShellMessages()
  const lifetime=useModelRequestScope(request)
  const [state,setState]=useState<{scope:object;cid:string|null;catalog:ExecutionCatalog;draft?:ExecutionModeId}|null>(null)
  const [status,setStatus]=useState<{scope:object;cid:string|null;busy:boolean;error:string}|null>(null)
  const pendingCreated=useRef<{cid:string;mode:ExecutionModeId;owner:typeof lifetime.owner}|null>(null)
  const nonce=useRef(0)
  const currentCid=useRef(conversationId);currentCid.current=conversationId
  const owned=state?.scope===lifetime.scope&&state.cid===conversationId?state:null
  const ui=status?.scope===lifetime.scope&&status.cid===conversationId?status:null
  useEffect(()=>{
    const task=lifetime.begin(),serial=++nonce.current
    setStatus({scope:lifetime.scope,cid:conversationId,busy:true,error:''})
    task.request(endpoint+(conversationId?`?conversation_id=${encodeURIComponent(conversationId)}`:'')).then(value=>{
      if(task.current()&&serial===nonce.current){const catalog=value as ExecutionCatalog;const remembered=!conversationId?readUiPreference(getAccount(),'conversation_execution_mode'):'';setState({scope:lifetime.scope,cid:conversationId,catalog,...(remembered===nativeMode&&nativeReady(catalog)?{draft:nativeMode}:{})})}
    }).catch(e=>{if(task.current()&&serial===nonce.current)setStatus({scope:lifetime.scope,cid:conversationId,busy:false,error:String(e)})}).finally(()=>{
      if(task.current()&&serial===nonce.current)setStatus(previous=>previous?{...previous,busy:false}:previous)
    })
    return()=>{nonce.current++}
  },[lifetime.scope,conversationId])
  const choose=async(mode:ExecutionModeId)=>{
    if(mode!==nativeMode||!lifetime.current()||!owned||ui?.busy||!nativeReady(owned.catalog))return
    if(!conversationId){const saved=writeUiPreference(getAccount(),'conversation_execution_mode',mode);if(saved.ok)setState({...owned,draft:mode});else setStatus({scope:lifetime.scope,cid:conversationId,busy:false,error:saved.error});return}
    const task=lifetime.begin(),serial=++nonce.current
    setStatus({scope:lifetime.scope,cid:conversationId,busy:true,error:''})
    try{
      const result=await task.request(`/api/v1/conversations/${encodeURIComponent(conversationId)}/execution-mode`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({execution_mode:mode,expected_revision:owned.catalog.selection_revision})})
      if(task.current()&&serial===nonce.current){setState({scope:lifetime.scope,cid:conversationId,catalog:result as ExecutionCatalog});const saved=writeUiPreference(getAccount(),'conversation_execution_mode',mode);if(!saved.ok)setStatus({scope:lifetime.scope,cid:conversationId,busy:false,error:`当前会话已保存；新会话偏好未保存：${saved.error}`})}
    }catch(e){if(task.current()&&serial===nonce.current)setStatus({scope:lifetime.scope,cid:conversationId,busy:false,error:String(e)})}
    finally{if(task.current()&&serial===nonce.current)setStatus(previous=>previous?{...previous,busy:false}:previous)}
  }
  // Capture owner with each queued request; a later account change cannot reuse it.
  const selected=owned&&nativeReady(owned.catalog)?nativeMode:undefined
  const native=owned?.catalog.modes.find(mode=>mode.id===nativeMode)
  const unavailable=owned&&!selected?(!native?text('chat.serviceNotReady'):!native.enabled?text('chat.serviceDisabled'):native.reason||text('chat.serviceNotReady')):''
  const persistCreated=async(cid:string,mode:ExecutionModeId,owner:typeof lifetime.owner)=>{
    if(mode!==nativeMode||!lifetime.current()||owner!==lifetime.owner)return
    if(currentCid.current!==cid){if(currentCid.current===null)pendingCreated.current={cid,mode,owner};return}
    const task=lifetime.begin(),serial=++nonce.current
    setStatus({scope:lifetime.scope,cid,busy:true,error:''})
    try{
      const catalog=await task.request(`${endpoint}?conversation_id=${encodeURIComponent(cid)}`) as ExecutionCatalog
      if(!task.current()||serial!==nonce.current||currentCid.current!==cid)return
      if(!nativeReady(catalog))throw new Error('对话服务当前不可用')
      const saved=catalog.selected_mode===mode?catalog:await task.request(`/api/v1/conversations/${encodeURIComponent(cid)}/execution-mode`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({execution_mode:mode,expected_revision:catalog.selection_revision})}) as ExecutionCatalog
      if(task.current()&&serial===nonce.current&&currentCid.current===cid)setState({scope:lifetime.scope,cid,catalog:saved})
    }catch(e){if(task.current()&&serial===nonce.current&&currentCid.current===cid)setStatus({scope:lifetime.scope,cid,busy:false,error:`执行方式偏好未保存：${String(e)}`})}
    finally{if(task.current()&&serial===nonce.current&&currentCid.current===cid)setStatus(previous=>previous?{...previous,busy:false}:previous)}
  }
  useEffect(()=>{
    const pending=pendingCreated.current
    if(!pending)return
    if(pending.owner!==lifetime.owner){pendingCreated.current=null;return}
    if(conversationId===pending.cid){pendingCreated.current=null;void persistCreated(pending.cid,pending.mode,pending.owner)}
    else if(conversationId)pendingCreated.current=null
  },[lifetime.scope,conversationId])
  return{catalog:owned?.catalog,selected,busy:ui?.busy??true,error:ui?.error||unavailable,choose,owner:lifetime.owner,current:lifetime.current,persistCreated}
}
export function ExecutionModeButtons({catalog,value,disabled,onChange,error}:{catalog?:ExecutionCatalog;value?:ExecutionModeId;disabled:boolean;onChange:(id:ExecutionModeId)=>void;error?:string}) {
 const reasonFor=(mode:ExecutionMode)=>[!mode.enabled?'后台未启用':'',!mode.available?mode.reason||'依赖尚未就绪':''].filter(Boolean).join(' · ')
 const current=catalog?.modes.find(mode=>mode.id===nativeMode)
 const selected=value===nativeMode?nativeMode:''
 return <div className="execution-mode-selector"><label className="execution-mode-label"><span>执行方式</span><select className="cfg-select execution-mode-select" aria-label="执行方式" value={selected} disabled={disabled||!catalog||!current} title={current?.description} onChange={event=>{if(event.target.value===nativeMode&&current&&!disabled&&!reasonFor(current))onChange(nativeMode)}}>
 {!selected&&<option value="" disabled>{error?'执行方式读取失败':catalog?'历史执行方式已封存，请选择DSH原生':'正在读取执行方式…'}</option>}
 {current&&<option value={nativeMode} disabled={!!reasonFor(current)}>{current.label}{reasonFor(current)?`（不可用：${reasonFor(current)}）`:''}</option>}
 </select></label>{current&&reasonFor(current)&&<span className="execution-mode-unavailable" role="status">{reasonFor(current)}</span>}{error&&<span className="execution-mode-error" role="alert">{error}</span>}</div>
}
export function ExecutionModeReceipt(_props:{value:unknown}) {
 // Execution receipts remain in stored output for diagnostics, not the chat UI.
 return null
}

/** Compatibility route; the management plugin owns this editor. */
export function ExecutionModeConfigPanel(_props:any){return null}
