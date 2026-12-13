import {useEffect, useRef, useState} from 'react'
import {getAccount, getToken} from './auth'
import {executeClientAction} from './client-action'
import type {InteractionRequest} from './conversation-interactions'

type Control = {terminal_id:string; control_token:string}
type Receipt = Awaited<ReturnType<typeof executeClientAction>>

export function ConversationClientAction({runId,request,control}:{runId:string;request:InteractionRequest;control?:Control}) {
  const [message,setMessage] = useState('')
  const [preview,setPreview] = useState<Record<string,unknown> | null>(null)
  const [busy,setBusy] = useState(false)
  const [resend,setResend] = useState(false)
  const [shareObservation,setShareObservation] = useState(true)
  const touched = useRef(false)
  const lifetime = useRef<AbortController | null>(null)
  const pendingReceipt = useRef<object | null>(null)
  const owner = useRef(getToken())
  const action = request.client_action
  const pending = request.status === 'pending'
  const url = '/api/v1/conversation-runs/'+encodeURIComponent(runId)+'/interactions/'+encodeURIComponent(request.request_id)
  function current(signal:AbortSignal) {
    return !signal.aborted && !!owner.current && owner.current === getToken()
  }
  async function post(path:string,body:object,signal:AbortSignal) {
    if (!current(signal)) throw Error('identity_changed')
    const response = await fetch(url+path,{method:'POST',signal,headers:{
      Authorization:'Bearer '+owner.current,'Content-Type':'application/json'
    },body:JSON.stringify(body)})
    const reply = await response.json()
    if (!current(signal) || !response.ok || reply.ok !== true) throw Error(reply.detail?.code || 'request_failed')
    return reply
  }
  async function sendReceipt(signal:AbortSignal) {
    if (!pendingReceipt.current) return
    try {
      await post('/answer',pendingReceipt.current,signal)
      pendingReceipt.current=null
      setResend(false)
      setMessage('本机回执已提交。')
    } catch {
      if (current(signal)) {
        setResend(true)
        setMessage('本机动作已结束，回执送达情况待核对。可重新提交同一份回执。')
      }
    }
  }
  async function perform(reject:boolean,signal:AbortSignal) {
    const account = getAccount()
    if (touched.current || !control || !pending || !action || !current(signal) || !account ||
        !request.expires_at || Date.now()/1000 >= request.expires_at) return
    touched.current=true
    setBusy(true)
    try {
      const claim = await post('/claim',{version:request.version,...control},signal)
      if (claim.handler!==action.handler || claim.request_id!==request.request_id || claim.version!==request.version ||
          !claim.operation || typeof claim.claim_token!=='string' ||
          (action.requires_confirmation && JSON.stringify(claim.operation)!==JSON.stringify(preview))) throw Error('invalid_claim')
      let result:Receipt
      if (reject) result={outcome:'rejected'}
      else {
        try {
          result=await executeClientAction(claim.handler,claim.operation,{tenantId:account.tenant_id,
            accountId:account.id,requestId:request.request_id,signal})
        } catch {result={outcome:'unknown'}}
      }
      if (!current(signal)) return
      if (!shareObservation && result.outcome === 'completed') {
        result = {outcome:'completed',reason:'observation_not_shared'}
      }
      pendingReceipt.current={...control,version:request.version,idempotency_key:crypto.randomUUID(),
        answer:{...result,claim_token:claim.claim_token}}
      await sendReceipt(signal)
    } catch {
      if (current(signal)) setMessage('本页未取得新的执行许可。请查看本轮状态。')
    } finally {if (current(signal)) setBusy(false)}
  }
  useEffect(()=>{
    const life=new AbortController()
    lifetime.current=life
    // A development remount cancels this timer before it can claim.
    if (control && pending && action?.requires_confirmation) {
      void post('/preview',{version:request.version,...control},life.signal).then(reply=>{
        if (reply.handler===action.handler && reply.request_id===request.request_id && reply.version===request.version && reply.operation) {
          setPreview(reply.operation)
        }
      }).catch(()=>{if(current(life.signal))setMessage('本页无法读取待执行动作。')})
    }
    const timer=pending && control && action?.requires_confirmation===false ?
      window.setTimeout(()=>void perform(false,life.signal),0) : undefined
    return ()=>{window.clearTimeout(timer);life.abort()}
  },[request.request_id,request.version,pending,control?.terminal_id,control?.control_token])
  const outcomes:Record<string,string>={completed:'已执行，本轮已收到回执。',unavailable:'当前设备或驱动不可用。请到工作台检查连接。',unknown:'执行结果未知。请先核对本机状态。',rejected:'已拒绝本次操作。'}
  const statusLabel:Record<string,string>={answered:outcomes[request.answer?.outcome] || '本机回执已收取。',rejected:'已拒绝本次操作。',expired:'操作请求已过期。',cancelled:'操作已取消。',interrupted:'操作已中断。'}
  if (!action) return null
  return <section className="interaction-card"><strong>本机操作</strong><p>{action.summary}</p>
    {pending && preview && <details open={JSON.stringify(preview).length>900}><summary>本次完整操作</summary><pre>{JSON.stringify(preview,null,2)}</pre></details>}
    {pending && !control && <p>此操作由发起本轮的页面执行。</p>}
    {pending && control && action.requires_confirmation && !touched.current && <>
      <label><input type="checkbox" checked={shareObservation} disabled={busy} onChange={event=>setShareObservation(event.target.checked)}/> 将本次观察发回对话</label>
      <button className="btn primary" disabled={busy||!preview} onClick={()=>lifetime.current&&void perform(false,lifetime.current.signal)}>允许本次操作</button>
      <button className="btn" disabled={busy||!preview} onClick={()=>lifetime.current&&void perform(true,lifetime.current.signal)}>拒绝</button>
    </>}
    {pending && resend && <button className="btn" disabled={busy} onClick={()=>{if(lifetime.current)void sendReceipt(lifetime.current.signal)}}>重新提交原回执</button>}
    <p role="status">{!pending ? (statusLabel[request.status] || '操作已结束。') : message || (busy?'正在处理本机操作…':'')}</p>
  </section>
}
