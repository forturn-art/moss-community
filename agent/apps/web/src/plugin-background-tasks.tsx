/** Generic declaration-driven background controls; plugin business stays in plugins. */
import {useEffect,useRef,useState} from 'react'
import {getAccount,getToken} from './auth'
import type {GovernanceRequest} from './plugin-governance'

type Draft={action:string;type:'daily'|'weekly';at:string;weekday:number;seconds:number;candidates:number}
const initial=(action:string):Draft=>({action,type:'daily',at:'08:30',weekday:0,seconds:60,candidates:10})
const identity=()=>JSON.stringify([getToken(),getAccount()?.id,getAccount()?.tenant_id])
const labels:Record<string,string>={active:'已配置',revoking:'正在停止并等待收尾',revoked:'已撤销',cleanup_pending:'仍有处理尚未结束',running:'执行中',success:'成功',incomplete:'部分完成',failed:'失败',stopped:'已停止',unknown:'提交结果待核对',interrupted:'已中断／结果待核实'}
const fromPlan=(p:any,action:string):Draft=>p?.task_id?{action:p.action,type:p.schedule.type,at:p.schedule.at,weekday:p.schedule.weekday??0,seconds:p.limits.seconds,candidates:p.limits.candidates}:initial(action)
export function backgroundReceipt(reply:any){
 if(reply?.ok!==true||!reply.result||typeof reply.result!=='object'||Array.isArray(reply.result))throw Error('后台操作未返回有效回执')
 return reply.result
}
export function backgroundErrorText(message:string){
 const errors:Record<string,string>={background_binding_changed:'插件版本、正式配置或账号权限已变化，请核对后重新保存计划。',background_revision_conflict:'计划已被修改，请刷新核对最新版本。',background_busy:'上一批仍在执行或收尾，请刷新核对。',background_revoked:'计划已撤销，请核对后重新保存。',background_processing_active:'旧宿主或处理仍在运行，不能恢复。',background_recovery_requires_revoke:'请先停止本批并关闭自动执行。',invalid_background_recovery:'核对证据不完整，请确认旧处理退出。',background_cleanup_pending:'上一批仍待清理，不能重新执行。',background_unavailable:'后台服务当前不可用，请稍后刷新核对。'}
 return errors[message]||message
}

export function backgroundRecoveryPayload(plan:any,pid:number,confirmed:boolean,evidence:string){
 if(!plan?.task_id||plan?.state!=='cleanup_pending'||plan?.last_run?.status!=='running'||!plan.last_run.id)throw Error('当前批次不满足恢复条件，请刷新。')
 if(!Number.isSafeInteger(pid)||pid<=0)throw Error('请填写原宿主进程号。')
 if(plan.last_run.execution_owner?.host_pid&&plan.last_run.execution_owner.host_pid!==pid)throw Error('原宿主进程号与实际批次不符。')
 if(!confirmed||evidence.trim().length<10||evidence.length>2000)throw Error('请核对旧进程和所有回调退出，并填写维护证据。')
 return {action:'recover_interrupted',task_id:plan.task_id,record_id:plan.last_run.id,expected_revision:plan.revision,verification:{original_host_pid:pid,all_processing_exited:true,evidence:evidence.trim()}}
}

export function PluginBackgroundTasks({pluginId,resourceId,actions,request,onDirtyChange}:{pluginId:string;resourceId?:string;actions:string[];request:GovernanceRequest;onDirtyChange?:(dirty:boolean)=>void}){
 const [resources,setResources]=useState<any[]>([]),[selected,setSelected]=useState(resourceId||''),[plan,setPlan]=useState<any>(null),[draft,setDraft]=useState(initial(actions[0]||'')),[saved,setSaved]=useState(initial(actions[0]||'')),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState(''),[loading,setLoading]=useState(true),[bindingChanged,setBindingChanged]=useState(false)
 const [recoveryPid,setRecoveryPid]=useState(''),[recoveryEvidence,setRecoveryEvidence]=useState(''),[recoveryConfirmed,setRecoveryConfirmed]=useState(false)
 const owner=useRef(identity()),alive=useRef(true),serial=useRef(0),controller=useRef<AbortController|null>(null)
 const current=(n:number)=>alive.current&&n===serial.current&&owner.current===identity()
 useEffect(()=>{setRecoveryPid(String(plan?.last_run?.execution_owner?.host_pid||''));setRecoveryEvidence('');setRecoveryConfirmed(false)},[plan?.task_id,plan?.revision,plan?.last_run?.id])
 const dirty=JSON.stringify(draft)!==JSON.stringify(saved)
 useEffect(()=>{onDirtyChange?.(dirty);return()=>onDirtyChange?.(false)},[dirty,onDirtyChange])
 useEffect(()=>{alive.current=true;const control=new AbortController();serial.current++
  const resourcesCurrent=()=>alive.current&&owner.current===identity()&&!control.signal.aborted
  request('/api/v1/resources',{signal:control.signal}).then(v=>{if(!resourcesCurrent())return;const rows=Array.isArray(v)?v:v?.items;if(!Array.isArray(rows))throw Error('资源列表读取失败');setResources(rows.filter((r:any)=>r.plugin===pluginId&&Number(r.active_version_no)>0))}).catch(e=>{if(resourcesCurrent()&&e.name!=='AbortError')setError(e.message||'资源列表读取失败')})
  const changed=()=>{if(owner.current!==identity()){serial.current++;control.abort();controller.current?.abort();setPlan(null);setResources([]);setBusy(false);setLoading(false);setError('账号已变化，请重新进入。')}}
  window.addEventListener('storage',changed)
  return()=>{alive.current=false;serial.current++;control.abort();controller.current?.abort();window.removeEventListener('storage',changed)}
 },[pluginId])
 const endpoint='/api/v1/hosted-plugins/'+encodeURIComponent(pluginId)+'/background'
 async function read(n:number,signal?:AbortSignal,replaceDraft=!dirty){
  const value=backgroundReceipt(await request(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'status',resource_id:selected}),signal}))
  if(!current(n))return
  if(value?.resource_id!==selected||(!value.task_id&&value.configured!==false))throw Error('后台计划来源不匹配')
  setPlan(value);const next=fromPlan(value,actions[0]);if(replaceDraft)setDraft(next);setSaved(next)
 }
 useEffect(()=>{setBindingChanged(false);if(!selected){setPlan(null);setLoading(false);return}const n=++serial.current;const ctrl=new AbortController();controller.current=ctrl;setLoading(true);setError('');setNotice('');setPlan(null)
  read(n,ctrl.signal).catch(e=>{if(current(n)&&e.name!=='AbortError')setError(e.message||'计划读取失败')}).finally(()=>{if(current(n))setLoading(false)})
  return()=>ctrl.abort()
 },[pluginId,selected])
 async function perform(action:'configure'|'set_enabled'|'run_now'|'cancel'|'recover_interrupted',enabled?:boolean){
  if(busy||loading||!selected||!plan||owner.current!==identity())return
  if(action==='run_now'&&plan.last_run?.status==='running')return
  const n=++serial.current;const ctrl=new AbortController();controller.current=ctrl;setBusy(true);setError('');setNotice('')
  try{
   let payload:any={action,task_id:plan.task_id,expected_revision:plan.revision}
   if(action==='configure'){
    if(!actions.includes(draft.action)||!/^([01]\d|2[0-3]):[0-5]\d$/.test(draft.at)||!Number.isInteger(draft.seconds)||draft.seconds<1||draft.seconds>120||!Number.isInteger(draft.candidates)||draft.candidates<1||draft.candidates>30)throw Error('请填写有效时间、1–120秒和1–30份的上限。')
    payload={action,target_action:draft.action,resource_id:selected,expected_revision:plan.revision??0,schedule:{type:draft.type,at:draft.at,timezone:'Asia/Shanghai',...(draft.type==='weekly'?{weekday:draft.weekday}:{})},limits:{seconds:draft.seconds,candidates:draft.candidates}}
   }else if(!plan.task_id)throw Error('请先保存后台计划。')
   if(action==='set_enabled')payload.enabled=enabled
   if(action==='recover_interrupted')payload=backgroundRecoveryPayload(plan,Number(recoveryPid),recoveryConfirmed,recoveryEvidence)
   backgroundReceipt(await request(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),signal:ctrl.signal}))
   await read(n,ctrl.signal,true)
   if(current(n)){if(action==='configure')setBindingChanged(false);setNotice(action==='configure'?'计划已保存并读回；首次保存为关闭。':action==='run_now'?'本次执行已发起；请刷新核对实际结果。':action==='recover_interrupted'?'旧批次已记为中断／结果待核实；自动保持关闭。核对当前正式配置后可重新保存计划。':action==='cancel'?'已提交停止请求；以刷新后的收尾状态为准。':enabled?'自动执行已启用并读回。':'自动执行已关闭并读回。')}
  }catch(e:any){if(current(n)&&e.name!=='AbortError'){if(e.message==='background_binding_changed')setBindingChanged(true);setError(backgroundErrorText(e.message||'操作未完成')+'；输入已保留，请刷新核对当前状态，勿盲目重复执行。')}}
  finally{if(current(n))setBusy(false)}
 }
 async function refresh(){if(busy||!selected)return;const n=++serial.current;setBusy(true);setError('');try{await read(n)}catch(e:any){if(current(n))setError(e.message||'读取失败')}finally{if(current(n))setBusy(false)}}
 const blocked=busy||loading||!plan||!selected
 return <article className="pg-panel">
  <div className="pg-heading"><div><h3>后台执行计划</h3><p>使用所选资源的正式配置；发现或分析结果仍需人工审核。自动执行首次关闭。</p></div><button className="btn" disabled={busy||!selected} onClick={()=>void refresh()}>刷新状态</button></div>
  {error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
  <label className="pg-default">资源<select aria-label="后台任务资源" value={selected} disabled={busy||dirty} onChange={e=>setSelected(e.target.value)}><option value="">选择已发布资源</option>{resources.map(r=><option key={r.id} value={r.id}>{r.name||r.id}</option>)}</select></label>
  {loading?<p role="status">正在读取后台计划…</p>:!selected?<p className="muted">选择资源后查看或保存本账号的执行计划。</p>:<>
   <p>当前状态：{plan?.task_id?labels[plan.state]||plan.state:'尚未配置'}{plan?.task_id&&` · ${plan.enabled?'自动执行开启':'自动执行关闭'}`}</p>
   <div className="pg-actions" style={{flexWrap:'wrap',gap:12}}>
    {actions.length>1&&<label className="pg-default">任务<select value={draft.action} disabled={blocked} onChange={e=>setDraft({...draft,action:e.target.value})}>{actions.map(a=><option key={a} value={a}>{a}</option>)}</select></label>}
    <label className="pg-default">频率<select aria-label="后台任务频率" value={draft.type} disabled={blocked} onChange={e=>setDraft({...draft,type:e.target.value as Draft['type']})}><option value="daily">每天</option><option value="weekly">每周</option></select></label>
    {draft.type==='weekly'&&<label className="pg-default">星期<select value={draft.weekday} disabled={blocked} onChange={e=>setDraft({...draft,weekday:Number(e.target.value)})}>{['一','二','三','四','五','六','日'].map((d,i)=><option value={i} key={i}>周{d}</option>)}</select></label>}
    <label className="pg-default">时间<input aria-label="后台任务时间" type="time" value={draft.at} disabled={blocked} onChange={e=>setDraft({...draft,at:e.target.value})}/></label>
    <label className="pg-default">单次秒数<input aria-label="后台任务秒数" type="number" min={1} max={120} value={draft.seconds} disabled={blocked} onChange={e=>setDraft({...draft,seconds:Number(e.target.value)})}/></label>
    <label className="pg-default">候选上限<input aria-label="后台候选上限" type="number" min={1} max={30} value={draft.candidates} disabled={blocked} onChange={e=>setDraft({...draft,candidates:Number(e.target.value)})}/></label>
   </div>
   <p className="muted">北京时间。来源、关键词和分析开关沿资源配置保存；这里仅保存计划和执行上限。</p>
   <div className="pg-actions"><button className="btn primary" disabled={blocked||!!plan?.task_id&&!dirty&&!bindingChanged&&plan.state==='active'} onClick={()=>void perform('configure')}>{bindingChanged?'重新保存计划':'保存计划'}</button>{dirty&&<button className="btn" disabled={busy} onClick={()=>setDraft({...saved})}>放弃修改</button>}
    {plan?.task_id&&<><label className="pg-switch-row"><span>自动执行</span><input type="checkbox" role="switch" aria-label="自动后台执行" checked={!!plan.enabled} disabled={blocked||dirty||plan.state!=='active'} onChange={e=>void perform('set_enabled',e.target.checked)}/></label><button className="btn" disabled={blocked||dirty||plan.state!=='active'||plan.last_run?.status==='running'} onClick={()=>void perform('run_now')}>立即执行一次</button><button className="btn" disabled={blocked||dirty||plan.state==='revoked'} onClick={()=>void perform('cancel')}>停止本批并关闭自动执行</button></>}
   </div>
   {plan?.state==='cleanup_pending'&&plan?.last_run?.status==='running'&&<fieldset disabled={blocked||dirty}>
    <legend>异常批次核对恢复</legend><p className="muted">仅在维护后确认原宿主、旧工作进程及所有回调已退出时操作；保留原结果，不标成功、不重跑。若旧处理仍在执行，请继续等待。</p>
    <label className="pg-default">原宿主进程号<input aria-label="异常批次原宿主进程号" type="number" min="1" value={recoveryPid} readOnly={!!plan.last_run.execution_owner?.host_pid} onChange={e=>setRecoveryPid(e.target.value)}/></label>
    <label className="pg-default">维护核对证据<textarea aria-label="异常批次维护核对证据" maxLength={2000} value={recoveryEvidence} onChange={e=>setRecoveryEvidence(e.target.value)}/></label>
    <label><input type="checkbox" checked={recoveryConfirmed} onChange={e=>setRecoveryConfirmed(e.target.checked)}/>已核对所有旧处理物理退出，业务提交结果仍待核实</label>
    <button className="btn" disabled={!recoveryConfirmed||recoveryEvidence.trim().length<10||!recoveryPid} onClick={()=>void perform('recover_interrupted')}>核对后恢复</button>
   </fieldset>}
   {plan?.last_run?.status==='running'&&<p className="muted" role="status">当前批次仍在执行或等待收尾，不能再次执行；可停止本批并刷新核对。</p>}
   <p>下一计划：{plan?.next_run_at?new Date(plan.next_run_at).toLocaleString('zh-CN',{hour12:false}):'未安排'}</p>
   <p>最近结果：{plan?.last_run?`${labels[plan.last_run.status]||plan.last_run.status} · ${plan.last_run.finished_at||plan.last_run.started_at||'时间未返回'}`:'尚无实际执行记录'}</p>
  </>}
 </article>
}
