import {StateDot} from './state-dot'

/** Only the account-scoped latest run is evidence of completion; legacy idle/done is not. */
export function ConversationStatusIndicator({conversation:c,showRunning=true}:{conversation:{status:string;unread?:boolean;turn_busy?:boolean;latest_run_status?:string|null;background_activity?:'running'|'cleanup_pending'|null};showRunning?:boolean}) {
  const raw=c.latest_run_status
  const turnRunning=c.turn_busy===true||c.status==='thinking'
  const backgroundRunning=c.background_activity==='running'||c.background_activity==='cleanup_pending'
  const running=turnRunning||backgroundRunning
  const state=running?'running':(raw==='ok'||raw==='done')&&c.unread===true?'success':raw==='needs_input'?'needs_input':raw==='cancelled'?'cancelled':['error','failed','timeout'].includes(raw||'')?'error':null
  const label=state==='running'?(turnRunning?'正在运行':c.background_activity==='cleanup_pending'?'后台收尾中':'后台运行中'):state==='success'?'未读回复':state==='needs_input'?'待补充':state==='cancelled'?'已取消':state==='error'?'执行失败':undefined
  return <span className="conv-dot" aria-label={label} title={label}>{state==='running'?(showRunning?<StateDot state="ongoing"/>:null):state==='success'?<span className="conv-dot-blue" aria-hidden="true"/>:state==='error'?<StateDot state="error"/>:state==='needs_input'?<StateDot state="warning"/>:state==='cancelled'?<span className="conv-dot-cancelled" aria-hidden="true"/>:null}</span>
}
