import {useEffect, useRef, useState} from 'react'
import {ConversationClientAction} from './conversation-client-action'
import {getAccount, getToken} from './auth'
import {createConversationAnswerId, createConversationControlToken, getConversationTerminalId} from './conversation-terminal'

type Item = {id:string; content:string; status:'pending'|'in_progress'|'completed'}
type Question = {id:string; question:string; detail?:string; header?:string; options?:{label:string;description?:string}[]; multiSelect?:boolean; intent?:{kind:string}}
export type InteractionRequest = {run_id:string;request_id:string;version:string;kind:'questions'|'approval'|'client_action';client_action?:{handler:string;operation_digest:string;summary:string;requires_confirmation:boolean};status:string;expires_at:number|null;waiting_policy?:string;reason_code?:string;questions?:Question[];operation?:{tool_name:string;call_id:string;arguments_sha256:string;arguments_summary:string;reason:string};answer?:any;answer_revision?:number;answer_terminal_id?:string|null}
export type InteractionSnapshot = {schema_version:1;plan:null|{run_id:string;version:string;items:Item[]};requests:InteractionRequest[];execution_wait?:{request_id:string;version:string;state:'waiting_capacity'|'resumed'}}
export function reduceInteraction(snapshot:InteractionSnapshot|undefined, event:any, runId:string):InteractionSnapshot|undefined {
  if (!event || event.run_id !== runId || event.schema_version !== 1) return snapshot
  const current = snapshot || {schema_version:1 as const,plan:null,requests:[]}
  if(event.type==='interaction_wait_state'&&['waiting_capacity','resumed'].includes(event.state)&&current.requests.some(r=>r.request_id===event.request_id&&r.version===event.version))return {...current,execution_wait:{request_id:event.request_id,version:event.version,state:event.state}}
  if (event.type === 'interaction_plan') return {...current,plan:event}
  if (event.type === 'interaction_request') return {...current,requests:[...current.requests.filter(r=>r.request_id!==event.request_id),event]}
  if (event.type === 'interaction_answer' || event.type === 'interaction_settled') return {...current,requests:current.requests.map(r=>r.request_id!==event.request_id?r:{...r,status:event.type==='interaction_answer'?(event.answer?.outcome==='rejected'?'rejected':'answered'):event.status,answer:event.answer||r.answer,reason_code:event.reason_code||r.reason_code})}
  return snapshot
}
export function readInteractions(value:any, runId:string):InteractionSnapshot|undefined {
  if (value?.schema_version !== 1 || !Array.isArray(value.requests)) return undefined
  return {schema_version:1,plan:value.plan?.run_id===runId?value.plan:null,requests:value.requests.filter((r:any)=>r.run_id===runId),...(value.execution_wait&&['waiting_capacity','resumed'].includes(value.execution_wait.state)&&value.requests.some((r:any)=>r.run_id===runId&&r.request_id===value.execution_wait.request_id&&r.version===value.execution_wait.version)?{execution_wait:value.execution_wait}:{})}
}
const stateLabels:Record<string,string> = {pending:'等待答复',answered:'答复已受理',rejected:'已拒绝',expired:'已过期',cancelled:'已停止',interrupted:'已中断'}
const errors:Record<string,string> = {not_owner:'本终端已无答复权限，请刷新查看。',interaction_version_conflict:'请求已变化，请刷新查看。',idempotency_conflict:'答复与原提交冲突，请刷新核对。',interaction_already_answered:'该请求已有答复，请刷新核对。',interaction_expired:'该请求已过期。',interaction_cancelled:'该请求已取消。',interaction_interrupted:'该请求已中断。',not_found:'该运行不存在或已无访问权限。',interaction_not_found:'该请求不存在或已无访问权限。',invalid_interaction_answer:'答案不完整或格式不符，请核对。'}
function identity(){return JSON.stringify([getToken(),getAccount()?.tenant_id,getAccount()?.id])}
type Control = {terminal_id:string;control_token:string}
const receiptTimeoutMs = 10_000
function receiptSignal():AbortSignal {
  if(typeof AbortSignal.timeout==='function')return AbortSignal.timeout(receiptTimeoutMs)
  const controller=new AbortController()
  window.setTimeout(()=>controller.abort(),receiptTimeoutMs)
  return controller.signal
}

export function ConversationRunPlan({plan, expanded = false}: {plan: NonNullable<InteractionSnapshot['plan']>; expanded?: boolean}) {
  return <details open={expanded}>
    <summary>本轮计划</summary>
    <ul>{plan.items.map(item=><li key={item.id}>
      <span className="muted">{({pending:'待处理',in_progress:'进行中',completed:'已完成'})[item.status]} · </span>{item.content}
    </li>)}</ul>
    <div className="muted">计划进度不代表业务已提交。</div>
  </details>
}

export function ConversationInteractions({runId,snapshot,control,onSnapshot,onCancel,showPlan=true}:{runId:string;snapshot?:InteractionSnapshot;control?:Control;onSnapshot:(value:InteractionSnapshot)=>void;onCancel?:()=>void;showPlan?:boolean}) {
  if (!snapshot) return null
  const plan = showPlan ? snapshot.plan : null
  if (!plan && !snapshot.requests.length) return null
  return <section aria-label="计划与交互" className="summary-body conversation-interactions">
    {plan && <ConversationRunPlan plan={plan} expanded />}
    {snapshot.execution_wait?.state==='waiting_capacity'&&<p className="interaction-hint" role="status">正在等待执行名额，暂未开始后续处理。</p>}
    {snapshot.requests.map(request=>request.kind==='client_action' ? <ConversationClientAction key={request.request_id} runId={runId} request={request} control={control}/> : <InteractionForm key={`${runId}:${request.request_id}:${request.version}`} runId={runId} request={request} control={control} onSnapshot={onSnapshot} onCancel={onCancel}/>)}
  </section>
}
type AnswerDraft = Record<string,{selected:string[];custom:string}>
type SubmittedAnswer = {id:string;selected:string[];custom?:string}
function InteractionForm({runId,request,control:originalControl,onSnapshot,onCancel}:{runId:string;request:InteractionRequest;control?:Control;onSnapshot:(value:InteractionSnapshot)=>void;onCancel?:()=>void}) {
  const draftKey='dsh_interaction_draft:'+JSON.stringify([getAccount()?.tenant_id,getAccount()?.id,runId,request.request_id,request.version])
  const [draft,setDraft]=useState<AnswerDraft>(()=>{
    try { const saved=JSON.parse(sessionStorage.getItem(draftKey)||'{}'),result:AnswerDraft={}
      for(const q of request.questions||[]){
        const value=saved[q.id]
        if(!value||!Array.isArray(value.selected)||typeof value.custom!=='string')continue
        const selected=value.selected.filter((label:unknown)=>typeof label==='string'&&q.options?.some(option=>option.label===label))
        const custom=value.custom.slice(0,4000)
        result[q.id]={selected:q.multiSelect?selected:custom.trim()?[]:selected.slice(0,1),custom}
      }
      return result
    } catch {return {}}
  })
  const [expanded,setExpanded]=useState<Record<string,boolean>>({})
  const attemptKey=draftKey+':submission'
  const [recoveredAttempt]=useState(()=>{
    try { const saved=JSON.parse(sessionStorage.getItem(attemptKey)||'null')
      return request.status==='pending'&&saved?.version===request.version&&typeof saved.idempotency_key==='string'&&typeof saved.terminal_id==='string'&&saved.answer&&typeof saved.answer==='object'?saved:null
    } catch {return null}
  })
  const [message,setMessage]=useState(''),[sending,setSending]=useState(false),[unknown,setUnknown]=useState(!!recoveredAttempt),[accepted,setAccepted]=useState(false),[retryReady,setRetryReady]=useState(false),[now,setNow]=useState(Date.now())
  const [resumed,setResumed]=useState<{control:Control;revision:number}>()
  const resumeAttempt=useRef<(Control&{expected_answer_revision:number})|null>(null)
  const mounted=useRef(true),locked=useRef(false),submission=useRef<{version:string;idempotency_key:string;answer:any;terminal_id:string;control_token?:string}|null>(recoveredAttempt)
  const owner=useRef(identity())
  useEffect(()=>{mounted.current=true;const timer=window.setInterval(()=>setNow(Date.now()),1000);return()=>{mounted.current=false;clearInterval(timer)}},[])
  useEffect(()=>{
    if(identity()!==owner.current)return
    try { if(accepted||request.status!=='pending'){sessionStorage.removeItem(draftKey);sessionStorage.removeItem(attemptKey)}else sessionStorage.setItem(draftKey,JSON.stringify(draft)) } catch {/* Storage unavailability must not discard the live draft. */}
  },[draft,draftKey,accepted,request.status])
  const current=()=>mounted.current&&identity()===owner.current
  const userWait=request.kind==='questions'&&request.waiting_policy==='user'&&request.expires_at===null
  const expired=!userWait&&(!Number.isFinite(request.expires_at)||now/1000>=(request.expires_at ?? 0))
  const pending=request.status==='pending'&&!expired&&!accepted
  const answerRevision=request.answer_revision ?? 0
  const ownsResumedAnswer = resumed && (resumed.revision>answerRevision ||
    resumed.revision===answerRevision && request.answer_terminal_id===resumed.control.terminal_id)
  const control=ownsResumedAnswer ? resumed.control : answerRevision===0 ? originalControl : undefined
  const resumable=pending&&userWait&&Number.isSafeInteger(request.answer_revision)&&!control
  const editable=pending&&!!control&&!sending&&!unknown&&identity()===owner.current
  const refresh=async(answerControl=control,verifyAttempt=unknown)=>{
    const response=await fetch(`/api/v1/conversation-runs/${encodeURIComponent(runId)}`,{
      headers:{Authorization:'Bearer '+getToken()},signal:receiptSignal(),cache:'no-store'})
    const body=await response.json()
    if(!current())return false
    if(!response.ok)throw Error(errors[body.detail?.code]||'暂时无法读取请求状态。')
    const value=readInteractions(body.interactions,runId)
    if(!value)throw Error('服务未返回交互状态，请稍后刷新。')
    const original=value.requests.find(r=>r.request_id===request.request_id)
    const canRetry=body.status==='running'&&original?.status==='pending'&&original.version===request.version&&(!submission.current||submission.current.terminal_id===answerControl?.terminal_id)
    setRetryReady(canRetry)
    if(verifyAttempt && submission.current && original?.version===request.version){
      if(original.status==='answered'||original.status==='rejected'){
        setUnknown(false)
        setMessage(original.status==='rejected'?'已收到你的拒绝答复。':'答复已受理，等待执行结果。')
      }else if(canRetry){
        setMessage('当前仍在等待答复，可以点击「重交原答复」。')
      }
    }
    onSnapshot(value)
    return true
  }
  useEffect(()=>{
    if(!recoveredAttempt)return
    setMessage('正在核对上次提交结果；不会自动重复提交。')
    void refresh().catch(()=>{if(current())setMessage('上次提交结果尚未确认，请刷新交互状态后核对。')})
  },[])
  const resumeAnswer=async()=>{
    if(!resumable||locked.current||!current())return
    locked.current=true;setSending(true);setMessage('')
    try{
      const attempt=resumeAttempt.current ?? {expected_answer_revision:answerRevision,
        terminal_id:getConversationTerminalId(),control_token:createConversationControlToken()}
      resumeAttempt.current=attempt
      const response=await fetch(`/api/v1/conversation-runs/${encodeURIComponent(runId)}/interactions/${encodeURIComponent(request.request_id)}/resume-answer`,
        {method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+getToken()},signal:receiptSignal(),
          body:JSON.stringify({version:request.version,...attempt})})
      const body=await response.json()
      if(!current())return
      if(!response.ok){
        resumeAttempt.current=null
        setMessage('本题状态已变化，请核对后再操作。')
        try{await refresh()}catch{}
        return
      }
      if(body.ok!==true||body.state!=='answer_control_transferred'||body.run_id!==runId||
          body.request_id!==request.request_id||body.answer_revision!==attempt.expected_answer_revision+1)
        throw Error('答复权回执无法确认')
      setResumed({control:{terminal_id:attempt.terminal_id,control_token:attempt.control_token},revision:body.answer_revision})
      resumeAttempt.current=null
      setMessage('已切换到当前页面。')
      try{await refresh(attempt)}catch{}
    }catch{
      if(current())setMessage('接续结果暂未确认。可以再点一次「接着答」，答案不会自动提交。')
    }finally{locked.current=false;if(current())setSending(false)}
  }
  const submit=async(answer:any,retry=false)=>{
    if(locked.current||!control||!current()||!(retry?unknown&&retryReady&&pending&&!!submission.current:editable))return
    locked.current=true;setSending(true);setRetryReady(false);setMessage('')
    try{
      let payload:string
      try{
        const attempt=retry ? submission.current : {version:request.version,idempotency_key:createConversationAnswerId(),answer}
        if(!attempt)throw Error('missing_submission')
        submission.current={...attempt,...control}
        payload=JSON.stringify(submission.current)
        const {control_token: _secret,...saved}=submission.current
        try {sessionStorage.setItem(attemptKey,JSON.stringify(saved))} catch {/* Keep the exact attempt in memory. */}
      }catch{
        setMessage('答复尚未发送，已保留你的选择。请重新提交。')
        if(retry)setRetryReady(true)
        return
      }
      let response:Response
      const reconcile=async()=>{
        if(!current())return
        setUnknown(true);setMessage('正在核对本次答复是否已收到。')
        try{await refresh(control,true)}catch{if(current())setMessage('暂时无法核实是否收到答复。恢复连接后，点击「刷新交互状态」。')}
      }
      try{response=await fetch(`/api/v1/conversation-runs/${encodeURIComponent(runId)}/interactions/${encodeURIComponent(request.request_id)}/answer`,{
        method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+getToken()},body:payload,signal:receiptSignal()})}
      catch{await reconcile();return}
      if(!current())return
      let body:any
      try{body=await response.json()}catch{await reconcile();return}
      if(!current())return
      if(!response.ok){
        setMessage(errors[body.detail?.code]||'答复未受理，请核对后重试。')
        if(response.status!==422){setUnknown(true);try{await refresh()}catch{}}
        else {setUnknown(false);submission.current=null;try{sessionStorage.removeItem(attemptKey)}catch{}}
        return
      }
      if(body?.ok!==true||body.state!=='accepted'||body.run_id!==runId||body.request_id!==request.request_id){await reconcile();return}
      try {sessionStorage.removeItem(attemptKey)}catch{}
      setAccepted(true);setMessage('答复已受理，等待执行结果。')
      try{await refresh(control,false)}catch{if(current())setMessage('答复已受理，状态暂未读回；请刷新查看执行结果。')}
    }finally{locked.current=false;if(current())setSending(false)}
  }
  const update=(id:string,value:{selected:string[];custom:string})=>setDraft(d=>({...d,[id]:value}))
  const submitQuestions=()=>{
    const missing=request.questions?.find(q=>!draft[q.id]?.selected.length&&!draft[q.id]?.custom.trim())
    if(missing){setMessage(`请先回答“${missing.header||missing.question}”。`);return}
    void submit({answers:(request.questions||[]).map(q=>({id:q.id,selected:draft[q.id]?.selected||[],...(draft[q.id]?.custom.trim()?{custom:draft[q.id].custom.trim()}:{})}))})
  }
  const emptyCustomChoice=request.questions?.some(q=>q.options?.length&&!q.multiSelect&&expanded[q.id]&&!draft[q.id]?.selected.length&&!draft[q.id]?.custom.trim())
  const status = request.status !== 'pending' ? request.status : accepted
    ? (submission.current?.answer?.outcome === 'rejected' ? 'rejected' : 'answered')
    : expired ? 'expired' : 'pending'
  const singleChoice = request.kind === 'questions' && !!request.questions?.length &&
    request.questions.every(q => !q.multiSelect && q.options?.length)
  const showAnswers = singleChoice && status === 'answered'
  const submitted:SubmittedAnswer[] = request.answer?.answers ?? (accepted ? submission.current?.answer?.answers : undefined) ?? []
  const heading = request.kind === 'approval' ? '核对本次操作' : showAnswers ? '问卷答复'
    : singleChoice && status !== 'pending' ? '本轮问卷' : '需要你补充'
  return <div className="interaction-request">
    <div className="interaction-heading"><strong>{heading}</strong><span className="interaction-state">{request.reason_code==='permission_changed'?'权限已变化':stateLabels[status]||status}</span></div>
    {request.reason_code==='permission_changed'&&<p className="interaction-hint">当前授权已变化，本轮已中断。请核对账号授权后再发起新的任务。</p>}
    {pending&&request.kind==='questions'&&<p className="interaction-hint">等待你补充，提交后继续</p>}
    {showAnswers && <dl className="interaction-answers" aria-label="已提交的答复">
      {request.questions?.map(q => {
        const answer = submitted.find(item => item.id === q.id)
        const text = [...(answer?.selected ?? []), answer?.custom].filter(Boolean).join('；')
        return <div key={q.id}><dt>{q.header || q.question}</dt><dd>{text || '此题答复未返回'}</dd></div>
      })}
    </dl>}
    {request.kind==='questions'&&!showAnswers&&request.questions?.map((q,index)=>{
      const value=draft[q.id]||{selected:[],custom:''},title=q.header||q.question
      const hasOptions=!!q.options?.length,exclusive=hasOptions&&!q.multiSelect,customOpen=!hasOptions||expanded[q.id]||!!value.custom
      const group=`${runId}:${request.request_id}:${q.id}`
      const customSelected=!value.selected.length&&(!!expanded[q.id]||!!value.custom)
      return <fieldset className="interaction-question" key={q.id} disabled={!editable}>
        <legend><span className="interaction-number" aria-hidden="true">{index+1}</span>{title}</legend>
        {q.header&&q.header!==q.question&&<p className="interaction-question-text">{q.question}</p>}
        {q.detail&&q.detail!==q.question&&<p className="interaction-detail">{q.detail}</p>}
        {q.intent?.kind==='plan-review'&&<p className="muted">此处仅审阅计划，具体业务操作仍需按原流程确认。</p>}
        {hasOptions&&<div className="interaction-options">{q.options!.map(option=><label className={`interaction-option${value.selected.includes(option.label)?' is-selected':''}`} key={option.label}>
          <input type={q.multiSelect?'checkbox':'radio'} name={group} aria-label={option.label} checked={value.selected.includes(option.label)} onChange={e=>update(q.id,{selected:q.multiSelect?(e.target.checked?[...value.selected,option.label]:value.selected.filter(s=>s!==option.label)):[option.label],custom:q.multiSelect?value.custom:''})}/>
          <span><span className="interaction-option-title">{option.label}</span>{option.description&&<span className="interaction-option-detail">{option.description}</span>}</span>
        </label>)}
          {exclusive&&<div className={`interaction-option interaction-custom-option${customSelected?' is-selected':''}`}>
            <label><input type="radio" name={group} checked={customSelected} onChange={()=>{
              setExpanded(state=>({...state,[q.id]:true}))
              update(q.id,{selected:[],custom:value.custom})
            }}/><span>自行输入</span></label>
            <div className="interaction-custom"><textarea aria-label={`${title} · 自行输入`} rows={2} maxLength={4000} placeholder="输入你的答案…" value={value.custom} onChange={e=>{
              setExpanded(state=>({...state,[q.id]:true}))
              update(q.id,{selected:[],custom:e.target.value})
            }}/></div>
          </div>}
        </div>}
        {hasOptions&&!exclusive&&!customOpen&&<button className="btn sm interaction-other" aria-label={`补充其他答案：${title}`} onClick={()=>setExpanded(state=>({...state,[q.id]:true}))}>补充其他答案</button>}
        {!exclusive&&customOpen&&<label className="interaction-custom">{hasOptions&&<span>其他补充</span>}<textarea aria-label={hasOptions?`${title} · 其他补充`:title} rows={hasOptions?2:3} maxLength={4000} placeholder={hasOptions?'填写其他答案或说明':'在这里填写'} value={value.custom} onChange={e=>update(q.id,{selected:q.multiSelect?value.selected:[],custom:e.target.value})}/></label>}
      </fieldset>
    })}
    {request.kind==='approval'&&request.operation&&<><p className="interaction-question-text">{request.operation.arguments_summary}</p><p>{request.operation.reason}</p><details><summary>核对本次调用</summary><div>{request.operation.tool_name} · {request.operation.call_id}</div><div>参数指纹：{request.operation.arguments_sha256}</div></details><p className="muted">仅针对本次调用；业务权限和原有确认流程仍然有效。</p></>}
    {pending&&!control&&<p className="muted">{resumable?'接着答后，本题的提交权限会移到当前页面。':'当前页面没有原运行控制凭据，仅可查看；请回到发起本轮的终端。'}</p>}
    {request.answer&&!showAnswers&&<details><summary>已提交的答复</summary><pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{request.kind==='approval'?(request.answer.outcome==='rejected'?'拒绝':'仅允许本次调用'):(request.answer.answers||[]).map((a:any)=>[...(a.selected||[]),a.custom].filter(Boolean).join('；')||'未补充').join('\n')}</pre></details>}
    {message&&<p className="interaction-message" role="status">{message}</p>}
    <div className={`interaction-actions${pending&&control&&request.kind==='questions'?' interaction-actions-question':''}`}>
      {pending&&control&&request.kind==='approval'&&request.operation&&<><button className="btn primary" disabled={!editable} onClick={()=>void submit({outcome:'allowed-once'})}>仅允许本次调用</button><button className="btn" disabled={!editable} onClick={()=>void submit({outcome:'rejected'})}>拒绝</button></>}
      {unknown&&retryReady&&pending&&control&&<button className="btn" disabled={sending} onClick={()=>void submit(submission.current?.answer,true)}>重交原答复</button>}
      {pending&&originalControl&&onCancel&&<button className="btn" disabled={sending} onClick={onCancel}>取消本轮</button>}
      <button className="btn sm interaction-refresh" disabled={sending} onClick={()=>void refresh().catch(()=>{if(current())setMessage('暂时无法读取请求状态，请稍后刷新。')})}>刷新交互状态</button>
      {resumable&&<button className="btn primary interaction-continue" disabled={sending} onClick={()=>void resumeAnswer()}>接着答</button>}
      {pending&&control&&request.kind==='questions'&&<button className="btn primary interaction-continue" disabled={!editable||emptyCustomChoice} onClick={submitQuestions}>{sending?'正在提交…':'提交并继续'}</button>}
    </div>
  </div>
}
