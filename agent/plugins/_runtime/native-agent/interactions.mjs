/** Product answerer on pinned SDK public waterfalls; no new Agent Loop. */
import {createHash} from 'node:crypto';
export const nativeInteractionTools = ['todo_write','ask_user_question','exit_plan_mode'];
const hash = value => createHash('sha256').update(value).digest('hex');
const payloadLimit=65536;
export function nativePlan(event) {
  if(event.type!=='todo/write')return null;
  const todos=event.data?.todos;
  if(!Array.isArray(todos)||todos.length>100||!Number.isSafeInteger(event.seq))throw Error('INVALID_NATIVE_PLAN');
  const contents=new Set();
  for(const item of todos) {
    if(!item||Object.keys(item).length!==2||typeof item.content!=='string'||!item.content.trim()
      ||item.content.length>2000||contents.has(item.content)
      ||!['pending','in_progress','completed'].includes(item.status))throw Error('INVALID_NATIVE_PLAN');
    contents.add(item.content);
  }
  if(Buffer.byteLength(JSON.stringify(todos))>payloadLimit)throw Error('NATIVE_PLAN_TOO_LARGE');
  return {type:'native_plan',native_seq:event.seq,todos};
}
function boundOperation(exec, reason) {
  // Fixed display vocabulary from actual arguments; no credentials or code.
  const args=exec.arguments;
  if(reason!==undefined&&(typeof reason!=='string'||reason.length>2000))return null;
  if(!args||typeof args!=='object'||Array.isArray(args))return null;
  const fileRead=exec.name==='read_office';
  const keys=fileRead?['file_id','view','page_start','sheet','range','offset','limit']:
    ['file_id','resource_id','record_id','proposal_id','confirmation_id','path','action'];
  if(Object.keys(args).some(key=>!keys.includes(key)))return null;
  const display={};
  for(const key of keys) {
    const value=args[key];
    if(value!==undefined) {
      if(fileRead&&['page_start','offset','limit'].includes(key)) {
        if(!Number.isSafeInteger(value)||value<(key==='offset'?0:1)||(key==='limit'&&value>32000))return null;
      } else {
        if(typeof value!=='string'||!value.trim()||value.length>500)return null;
        if(fileRead&&key==='view'&&!['text','structure','workbook'].includes(value))return null;
      }
      display[key]=value;
    }
  }
  if(fileRead&&!Object.hasOwn(display,'file_id'))return null;
  if(!Object.keys(display).length)return null;
  const serialized=JSON.stringify(args);
  if(Buffer.byteLength(serialized)>payloadLimit)return null;
  return {tool_name:exec.name,call_id:exec.callId,arguments_sha256:hash(serialized),
    arguments_summary:JSON.stringify(display),reason:typeof reason==='string'&&reason.trim()&&reason.length<=2000?reason:'核对当前具体工具调用'};
}
export function installInteractionAnswerer(agent,state,host) {
  const executions=new Map(), grants=new Map();
  agent.on('tools/pre-execute',async(exec,next)=>{
    if(state.running&&state.interactions===true)executions.set(exec.callId,exec);
    return next();
  },{prepend:true}); // Observe identity before ask/deny short-circuits; never override the decision.
  agent.on('tools/result',exec=>{executions.delete(exec.callId);});
  agent.on('user-questions/request',async(req,next)=>{
    if(!state.running||!state.interactions||req.agent!==state.handle.agent)return next();
    const callId=req.wait?.callId??req.questions?.find(q=>q.intent?.callId)?.intent.callId;
    const exec=callId?executions.get(callId):[...executions.values()].findLast(e=>e.name==='ask_user_question');
    if(!exec||!nativeInteractionTools.includes(exec.name))throw Error('INTERACTION_CALL_BINDING_REQUIRED');
    const payload={session_id:String(req.agent.session.id),kind:'questions',tool_name:exec.name,
      call_id:exec.callId,questions:req.questions};
    if(Buffer.byteLength(JSON.stringify(payload))>payloadLimit)throw Error('INTERACTION_TOO_LARGE');
    return host('interaction/request',payload,req.signal);
  });
  agent.on('approval/request',async(req,next)=>{
    if(!state.running||!state.interactions||req.agent!==state.handle.agent)return next();
    const exec=executions.get(req.callId);
    if(!exec||exec.name!==req.toolName||!state.allowed?.has(exec.name))return 'unavailable';
    const operation=boundOperation(exec,req.reason);
    if(!operation)return 'unavailable';
    const result=await host('interaction/request',{session_id:String(req.agent.session.id),kind:'approval',
      tool_name:exec.name,call_id:exec.callId,operation},req.signal);
    if(result?.outcome==='allowed-once')grants.set(exec.callId,{token:exec.token,hash:operation.arguments_sha256});
    return result?.outcome==='allowed-once'?'allowed-once':result?.outcome==='rejected'?'rejected':'unavailable';
  });
  const clear=()=>{executions.clear();grants.clear();};
  clear.check=exec=>{
    if(state.interactions===true&&exec.name==='todo_write') {
      try {nativePlan({type:'todo/write',seq:1,data:{todos:exec.arguments?.todos}});}
      catch {return 'INVALID_NATIVE_PLAN';}
    }
    const grant=grants.get(exec.callId);
    if(!grant)return undefined;
    grants.delete(exec.callId);
    if(grant.token!==exec.token||grant.hash!==hash(JSON.stringify(exec.arguments)))return 'INTERACTION_OPERATION_CHANGED';
    return undefined;
  };
  return clear;
}
