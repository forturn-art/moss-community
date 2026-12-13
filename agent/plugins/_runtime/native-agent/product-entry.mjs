/** Program-owned transport mounted into the complete official SDK composition. */
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
import {once} from 'node:events';
import {createHash,randomUUID} from 'node:crypto';
import {mkdtempSync,openSync,writeSync,readSync,readFileSync,closeSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {AsyncLocalStorage} from 'node:async_hooks';
import {openAgent} from './session-owner.mjs';
import {installPlatformStream} from './platform-stream.mjs';
import {toOpenAI} from './client.mjs';
import {executionLimits,modelCapabilities,translateRequest} from '../model-bridge/src/protocol.mjs';
import {nativeInteractionTools,installInteractionAnswerer,nativePlan} from './interactions.mjs';

// Mirrors the host execution budget; only idle ordinary-question waits stop time.
function executionTimer(milliseconds,onTimeout) {
  let total=milliseconds,left=milliseconds,revision=0,last=performance.now(),waiters=0,workers=0,timer=null,closed=false;
  const advance=()=>{const now=performance.now();if(!waiters||workers)left=Math.max(0,left-(now-last));last=now;};
  const arm=()=>{clearTimeout(timer);timer=null;if(!closed&&(!waiters||workers))timer=setTimeout(()=>{advance();if(left<=0)onTimeout();else arm();},Math.max(1,left));};
  const enter=wait=>{advance();if(wait)waiters++;else workers++;arm();let done=false;return()=>{if(done)return;done=true;advance();if(wait)waiters--;else workers--;arm();};};
  const select=receipt=>{
    if(!receipt||receipt.revision!==1||!Number.isFinite(receipt.total_ms)||
      !Number.isFinite(receipt.remaining_ms)||receipt.total_ms<=0||receipt.total_ms>3600000||
      receipt.remaining_ms<0||receipt.remaining_ms>receipt.total_ms)throw Error('INVALID_EXECUTION_BUDGET');
    if(revision===1){if(total!==receipt.total_ms)throw Error('EXECUTION_BUDGET_FROZEN');return;}
    advance();left=Math.max(0,Math.min(receipt.remaining_ms,left+receipt.total_ms-total));
    total=receipt.total_ms;revision=1;arm();
  };
  arm();return {wait:()=>enter(true),work:()=>enter(false),select,close(){advance();closed=true;clearTimeout(timer);}};
}

export const name = 'product-native-entry';
export const inject = ['agentLoop','agents','llm','sessionPersistence','sessions','workingDirectory','loader','tokenMeter','tools','attachments','goals','planMode','commands'];
const FRAME_LIMIT = 8 * 1024 * 1024, STREAM_LIMIT = 16 * 1024 * 1024;
const HOST_LIMIT = 32, REGISTER_IN_FLIGHT = 16, REGISTER_WAIT_LIMIT = 256;
const validId = value => typeof value === 'string' && /^[A-Za-z0-9_-]{1,160}$/.test(value);
const withdrawnCandidates = new Set(['read_project_doc','find_business_tools','find_files','use_resource','use_capability']);
const withdrawnFeedback = '该工具本轮不可用且不可执行；请使用当前已提供工具，或明确说明缺少可核查来源。';
const goalTools = ['create_goal','get_goal','update_goal'];
const modeCommands = new Set(['plan-on','plan-off','compact','goal','goal-pause','goal-resume','goal-clear']);
// Official 0.2.2-rc.5 section IDs and their declared tool dependencies.
// Scope the assembled guidance to actual tools without changing components,
// registered sections, instruction contexts or permission checks.
const sectionTools = {
  'tool:bash':['bash'], 'tool:jobs':['job_output','job_kill'],
  'tool:goal':['create_goal','update_goal'], 'tool:workflow':['workflow'],
  'tool:read':['read'], 'tool:write':['write'], 'tool:edit':['edit'],
  'tool:web_search':['web_search'], 'tool:web_fetch':['web_fetch'],
  'plan:policy':['exit_plan_mode','ask_user_question']
};
const managementErrors = new Set(['configuration_revision_conflict','runtime_changed_since_preview',
  'preview_missing_or_expired','preview_blocked','in_flight_requests','invalid_operation',
  'invalid_group_name','parent_id_required','invalid_service_scope','service_not_in_group',
  'group_cycle','invalid_managed_parent','disabled_entry_cannot_reload','entry_not_product_managed','reload_candidate_invalid']);

function nativeTimingRing() {
  const rows=new Array(128),origin=performance.now();let next=0,used=0,dumped=false,truncated=false;
  function sample(stage,frame=null,size=0) {
    try {
      if(!Number.isInteger(stage)||stage<0||stage>15||!Number.isSafeInteger(size)||size<0||size>64*1024*1024)return;
      const kinds=['request','reply','host_request','host_reply','result_chunk','event'];
      const kind=kinds.indexOf(frame?.type),candidate=frame?.id??frame?.binding?.id;
      const id=Number.isSafeInteger(candidate)&&candidate>=0?candidate:0;
      const at=Math.round((performance.now()-origin)*1000)/1000,cpu=process.cpuUsage();
      if(!Number.isFinite(at)||at<0||at>2147483647||![cpu.user,cpu.system].every(v=>Number.isSafeInteger(v)&&v>=0))return;
      if(used===128)truncated=true;
      rows[next]=[stage,kind<0?6:kind,id,at,size,cpu.user,cpu.system];
      next=(next+1)%128;used=Math.min(128,used+1);
    }catch{} // Sampling is never an execution outcome.
  }
  function lines() {
    if(dumped)return [];dumped=true;
    const ordered=Array.from({length:used},(_,i)=>rows[(used===128?next+i:i)%128]),result=[];
    for(let i=0;i<ordered.length;i+=32) {
      const part=ordered.slice(i,i+32);
      let line=JSON.stringify({schema_version:1,pid:process.pid,rows:part,truncated});
      while(part.length&&Buffer.byteLength('DSH_NATIVE_CHAIN_TIMING '+line+'\n')>=4096){part.pop();truncated=true;line=JSON.stringify({schema_version:1,pid:process.pid,rows:part,truncated});}
      if(part.length)result.push(line);
    }
    return result;
  }
  return {sample,lines};
}

const RESULT_CAP=64*1024*1024, RESULT_BLOCK=256*1024, SPOOL_BLOCK=64*1024;
let reservedResults=0;
const resultBinding=f=>({type:f.type,id:f.id,attempt:f.attempt});
function reserveResult(n){if(reservedResults+n>RESULT_CAP)throw Error('RESULT_CAPACITY');reservedResults+=n;}
// Synchronous bounded writes keep input dispatch bounded; never async-queue chunks.
function* jsonParts(value,cap,seen=new Set()){
  if(typeof value==='string'){
    if(value.length>cap)throw Error('RESULT_TOO_LARGE');yield Buffer.from('"');
    for(let at=0;at<value.length;at+=16384)yield Buffer.from(JSON.stringify(value.slice(at,at+16384)).slice(1,-1));
    yield Buffer.from('"');
  }else if(value!==null&&typeof value==='object'){
    if(seen.has(value))throw Error('INVALID_RESULT_JSON');seen.add(value);
    try{const array=Array.isArray(value);yield Buffer.from(array?'[':'{');let i=0;
      for(const key of Object.keys(value)){if(i++)yield Buffer.from(',');if(!array){yield* jsonParts(key,cap,seen);yield Buffer.from(':');}yield* jsonParts(value[key],cap,seen);}
      yield Buffer.from(array?']':'}');
    }finally{seen.delete(value);}
  }else{const text=JSON.stringify(value);if(text===undefined)throw Error('INVALID_RESULT_JSON');yield Buffer.from(text);}
}
export class ResultReceiver {
  constructor(policy,deadline=()=>performance.now()+300000){this.policy=policy;this.deadline=deadline;this.state=null;this.rejected=null;}
  close(){const s=this.state;this.state=null;if(s){clearTimeout(s.timer);try{closeSync(s.fd);}finally{try{rmSync(s.dir,{recursive:true,force:true});}finally{reservedResults-=s.total;}}}}
  accept(f){
    if(f.type==='result_chunk'&&f.phase==='abort')return this.read(f);
    if(this.rejected){const s=this.rejected;
      if(f.type!=='result_chunk'||f.message!==s.message||JSON.stringify(f.binding)!==JSON.stringify(s.binding)||--s.left<0||performance.now()>=s.deadline)throw Error('INVALID_RESULT_CHUNK');
      if(f.phase==='end'){this.rejected=null;return {...s.binding,ok:false,error:'RESULT_TRANSFER_FAILED'};}return null;
    }
    try{return this.read(f);}catch(e){
      this.close();const cap=f.binding&&this.policy(f.binding);
      if(e.message==='INVALID_RESULT_CHUNK'&&Number.isSafeInteger(cap)&&cap>0&&typeof f.message==='string'&&f.message.length===32){
        if(f.phase==='end')return {...f.binding,ok:false,error:'RESULT_TRANSFER_FAILED'};
        this.rejected={message:f.message,binding:f.binding,left:Math.ceil(cap/RESULT_BLOCK)+2,deadline:this.deadline(f.binding)};return null;
      }throw e;
    }
  }
  read(f){
    if(f.type!=='result_chunk'){if(this.state)throw Error('INVALID_RESULT_CHUNK');return f;}
    if(f.phase==='abort'){
      const s=this.state;
      if(!s||Object.keys(f).sort().join()!==['type','version','message','binding','phase','seq','reason'].sort().join()||
        f.version!==1||f.message!==s.message||JSON.stringify(f.binding)!==JSON.stringify(s.binding)||
        !Number.isSafeInteger(f.seq)||f.seq!==s.seq||!['request_timeout','request_cancelled','result_transfer_failed'].includes(f.reason)||
        performance.now()>=s.cleanupDeadline)throw Error('INVALID_RESULT_CHUNK');
      this.close();return {...s.binding,ok:false,error:'RESULT_TRANSFER_FAILED'};
    }
    const extra={begin:['total','sha256'],data:['seq','data'],end:['seq']}[f.phase];
    const fields=['type','version','message','binding','phase',...(extra??[])];
    if(!extra||Object.keys(f).sort().join()!==fields.sort().join()||f.version!==1||
      typeof f.message!=='string'||!/^[a-f0-9]{32}$/.test(f.message)||!f.binding||
      Object.keys(f.binding).sort().join()!=='attempt,id,type'||f.binding.attempt!==1)throw Error('INVALID_RESULT_CHUNK');
    const cap=this.policy(f.binding);
    if(!Number.isSafeInteger(cap)||cap<1||cap>RESULT_CAP)throw Error('INVALID_RESULT_CHUNK');
    if(f.phase==='begin'){
      if(this.state||!Number.isSafeInteger(f.total)||f.total<1||f.total>cap||
        typeof f.sha256!=='string'||!/^[a-f0-9]{64}$/.test(f.sha256))throw Error('INVALID_RESULT_CHUNK');
      reserveResult(f.total);let dir,fd;
      try{dir=mkdtempSync(join(tmpdir(),'dsh-result-'));fd=openSync(join(dir,'data'),'wx+',0o600);}
      catch(e){if(dir)rmSync(dir,{recursive:true,force:true});reservedResults-=f.total;throw e;}
      this.state={...f,dir,fd,size:0,seq:0,hash:createHash('sha256'),cleanupDeadline:this.deadline(f.binding)+5000};
      this.state.timer=setTimeout(()=>this.close(),Math.max(1,this.state.cleanupDeadline-performance.now()));this.state.timer.unref();return null;
    }
    const s=this.state;
    if(!s||s.message!==f.message||JSON.stringify(s.binding)!==JSON.stringify(f.binding)||
      !Number.isSafeInteger(f.seq)||s.seq!==f.seq)throw Error('INVALID_RESULT_CHUNK');
    if(f.phase==='data'){
      if(typeof f.data!=='string'||f.data.length>349528||!/^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/.test(f.data))throw Error('INVALID_RESULT_CHUNK');
      const b=Buffer.from(f.data,'base64');
      if(b.length!==Math.min(RESULT_BLOCK,s.total-s.size))throw Error('INVALID_RESULT_CHUNK');
      writeSync(s.fd,b);s.hash.update(b);s.size+=b.length;s.seq++;return null;
    }
    if(s.size!==s.total||s.hash.digest('hex')!==s.sha256)throw Error('INVALID_RESULT_CHUNK');
    const value=JSON.parse(readFileSync(join(s.dir,'data'),'utf8'));
    if(value.ok!==true||JSON.stringify(resultBinding(value))!==JSON.stringify(s.binding))throw Error('INVALID_RESULT_CHUNK');
    this.close();return value;
  }
}

export async function* apply(ctx, config) {
  const require = createRequire(config.anchor);
  if(config.models_enabled!==undefined && typeof config.models_enabled!=='boolean')throw Error('INVALID_MODEL_MODE');
  const modelsEnabled=config.models_enabled!==false;
  const {createUserMessage} = modelsEnabled ? await import(pathToFileURL(require.resolve('@deepseek-ai/dsh-llm')).href) : {};
  const {buildForkSeed} = modelsEnabled ? await import(pathToFileURL(require.resolve('@deepseek-ai/dsh-session')).href) : {};
  const {deepSeekImageTokens}=modelsEnabled ? await import(pathToFileURL(require.resolve('@deepseek-ai/dsh-llm-deepseek')).href) : {};
  const askUserTool=modelsEnabled ? await import(pathToFileURL(require.resolve('@deepseek-ai/dsh-tool-ask-user')).href) : null;
  const sessions = new Map(), opening = new Set(), calls = new Map();
  const permissionDenials = new WeakSet();
  const capacityScope = new AsyncLocalStorage();
  const resultScope = new AsyncLocalStorage();
  async function retireUnboundedInstructions(agent) {
    const session=agent.session;
    const visible=new Set(session.deriveMessages().map(message=>message.id));
    const candidates=[];
    await ctx.sessions.flush(session);
    const reader=await ctx.sessionPersistence.open(session.id,'read');
    try {
      for(let offset=0;offset<session.seq;offset+=128) {
        const {events}=await reader.read(offset,128);
        for(const event of events) {
          const message=event.data,source=message?.source;
          if(!visible.has(message?.id)||source?.kind!=='agent-instructions')continue;
          let unbounded=false;
          if(source.baseline===true) {
            try {
              const identity=JSON.parse(source.baselineIdentity);
              unbounded=identity.projectRoot!==''||
                JSON.stringify(identity.projectRootMarkers)!==JSON.stringify(['.product-native-root']);
            } catch {unbounded=true;}
          }
          candidates.push({seq:event.seq,unbounded});
        }
      }
    } finally {await reader.close();}
    if(!candidates.some(row=>row.unbounded))return;
    // Public native surface replacements keep every original audit event.
    // Replace source-tagged instruction contexts only, never user text,
    // business evidence or model answers. Remove old baselines last so an
    // interrupted migration remains recognizable on the next resume.
    candidates.sort((a,b)=>Number(a.unbounded)-Number(b.unbounded));
    for(const {seq} of candidates) session.append('user/message',
      createUserMessage({content:[],source:{kind:name}}),
      {surfaceOp:{op:'replace',startSeq:seq,endSeq:seq},sourceEventSeqs:[seq]});
    await ctx.sessions.flush(session);
  }
  let sequence = 0, buffer = Buffer.alloc(0), stopped = false, shuttingDown = false, output = Promise.resolve(), outputBytes = 0;
  // Coalesce only contiguous public text. Every other frame is an ordering
  // barrier, so audit/terminal replies cannot overtake buffered answer text.
  let inputStage='idle',outputStage='idle',timeoutProbeSent=false;
  const activeMethods=new Map();
  const diagnosticMethods=new Set(['session/history','session/exists','session/close','session/fork','session/open','session/prompt','governance/snapshot','governance/registrations','governance/preview','governance/apply','governance/append-approved-entries','governance/evolve-approved-entries','python/invoke','peer/bindings','startup/settle','shutdown']);
  const nativeTiming=nativeTimingRing();
  let pendingText = null;
  function flushText() {
    if (!pendingText) return;
    const pending = pendingText; pendingText = null;
    clearTimeout(pending.timer);
    try { sendRaw(pending.frame).then(pending.resolve,pending.reject); }
    catch(error) { pending.reject(error); }
  }
  function send(frame) {
    if (frame.type==='event' && frame.event?.type==='chunk' && typeof frame.event.text==='string') {
      const bytes=Buffer.byteLength(frame.event.text);
      if (pendingText && (pendingText.frame.session_id!==frame.session_id || pendingText.bytes+bytes>4096)) flushText();
      // Preserve an already-large native delta, without splitting Unicode or
      // changing the pre-existing frame/stream limits.
      if (bytes>4096) return sendRaw(frame);
      if (!pendingText) {
        let resolve,reject;
        const promise=new Promise((yes,no)=>{resolve=yes;reject=no;});
        pendingText={frame:{...frame,event:{...frame.event,text:''}},bytes:0,promise,resolve,reject,
          timer:setTimeout(flushText,50)};
      }
      const pending=pendingText;
      pending.frame.event.text+=frame.event.text;pending.bytes+=bytes;
      if (pending.bytes>=4096) flushText();
      return pending.promise;
    }
    flushText();
    return sendRaw(frame);
  }
  const yieldOutputTurn=()=>new Promise(resolve=>setImmediate(resolve));
  let prepareTail=Promise.resolve(),outputPumping=false,normalOutputBytes=0,outputClosed=null,sealedResultsBytes=0;
  // Keep a pending full inventory from delaying a narrow registration read.
  // Both FIFO queues still use the same bounded output pump.
  const snapshotQueueExpired=Symbol('snapshotQueueExpired');
  const isSnapshotRead=method=>method==='governance/snapshot'||method==='governance/registrations';
  const snapshotTails={inventory:Promise.resolve(),registrations:Promise.resolve()};
  function snapshotTurn(governance,read=()=>governance.snapshot(),kind='inventory') {
    const scope=resultScope.getStore();
    const task=snapshotTails[kind].then(async()=>{
      await yieldOutputTurn();
      if(stopped||shuttingDown||outputClosed||ctx.get('productCordisGovernance')!==governance)throw Error('GOVERNANCE_SCOPE_CLOSED');
      if(!scope)throw Error('GOVERNANCE_SCOPE_CLOSED');
      if(performance.now()>=scope.deadline)throw snapshotQueueExpired;
      return resultScope.run(scope,read);
    });
    snapshotTails[kind]=task.then(()=>scope?.snapshotFinished,()=>scope?.snapshotFinished);
    return task;
  }
  const resultTasks=new Set(),normalOutput=[],groupedOutput=[];
  const spoolWaiters=new Set();
  function wakeSpoolWaiters(error=null) {
    for(const done of [...spoolWaiters])done(error);
  }
  function closeOutput(error) {
    if(outputClosed)return;
    outputClosed=error;
    // No legal end/abort remains: refuse every later physical frame and free
    // queued jobs. A failed group can never leak a control frame into the pipe.
    for(const job of normalOutput.splice(0)){normalOutputBytes-=job.bytes;job.reject(error);}
    for(const job of groupedOutput.splice(0))job.reject(error);
    wakeSpoolWaiters(error);
  }
  async function reservePrepared(bytes,deadline) {
    while(reservedResults+bytes>RESULT_CAP) {
      if(outputClosed)throw outputClosed;
      // Only wait for this pump's already sealed older spool. Capacity owned
      // elsewhere keeps the original fail-closed rule, with no blind retries.
      if(sealedResultsBytes<reservedResults+bytes-RESULT_CAP)throw Error('RESULT_CAPACITY');
      if(performance.now()>=deadline)throw Error('RESULT_TIMEOUT');
      await new Promise((resolve,reject)=>{
        let timer,finished=false;
        const done=error=>{if(finished)return;finished=true;clearTimeout(timer);spoolWaiters.delete(done);error?reject(error):resolve();};
        spoolWaiters.add(done);
        const expire=()=>{
          const remaining=deadline-performance.now();
          if(remaining<=0)done(Error('RESULT_TIMEOUT'));
          else if(Number.isFinite(remaining))timer=setTimeout(expire,Math.min(remaining,2147483647));
        };
        expire();
      });
    }
    if(outputClosed)throw outputClosed;
    reserveResult(bytes);
  }
  function queueNormal(work,bytes=0) {
    if(outputClosed)throw outputClosed;
    if(normalOutputBytes+bytes>STREAM_LIMIT)throw Error('FRAME_TOO_LARGE');
    normalOutputBytes+=bytes;
    const task=new Promise((resolve,reject)=>normalOutput.push({work,resolve,reject,bytes,normal:true}));
    kickOutput();return task;
  }
  function queueGroup(work) {
    if(outputClosed)throw outputClosed;
    const task=new Promise((resolve,reject)=>groupedOutput.push({work,resolve,reject}));
    kickOutput();return task;
  }
  function kickOutput() {
    if(outputPumping)return;
    outputPumping=true;void pumpOutput();
  }
  async function runOutputJob(job) {
    try{job.resolve(await job.work());}catch(error){job.reject(error);}
    finally{if(job.normal)normalOutputBytes-=job.bytes;}
  }
  async function pumpOutput() {
    try {
      while(normalOutput.length||groupedOutput.length) {
        if(!groupedOutput.length){await runOutputJob(normalOutput.shift());continue;}
        const group=groupedOutput.shift();
        // Only a finite batch already ready at this boundary may pass a group.
        // Never insert a control/event frame inside begin..end/abort.
        await yieldOutputTurn();
        const ready=normalOutput.length;
        for(let i=0;i<ready;i++)await runOutputJob(normalOutput.shift());
        await runOutputJob(group);
      }
    }finally{outputPumping=false;if(normalOutput.length||groupedOutput.length)kickOutput();}
  }
  function queueFrame(frame,snapshotDeadline=null) {
    const line=JSON.stringify(frame)+'\n',bytes=Buffer.byteLength(line);
    if(bytes>FRAME_LIMIT)throw Error('FRAME_TOO_LARGE');
    // Retain only immutable encoded bytes; no second serialization on dispatch.
    const identity={type:frame.type,id:frame.id};
    nativeTiming.sample(11,identity,bytes);
    return queueNormal(()=>sendPhysical(identity,null,snapshotDeadline,line),bytes);
  }
  function sendRaw(frame) {
    nativeTiming.sample(7,frame);
    const scope=resultScope.getStore();
    if(frame.type==='reply'&&frame.ok===true&&scope?.cap){
      if(performance.now()>=scope.deadline){
        const bytes=Buffer.byteLength(JSON.stringify(frame))+1;
        if(performance.now()>=scope.deadline+5000||!['completed','cancelled','revoked'].includes(frame.result?.status)||bytes>FRAME_LIMIT||bytes-1>scope.cap)throw Error('RESULT_TIMEOUT');
        return queueFrame(frame);
      }
      return sendResult(frame,scope.cap,scope.deadline);
    }
    return queueFrame(frame,scope?.snapshot?scope.deadline:null);
  }
  // Python results arrive as privately owned JSON DTOs. Seal once; preparation
  // owns neither stdout nor a result group and yields within bounded quanta.
  async function prepareResult(frame,budget,deadline) {
    nativeTiming.sample(13,frame);
    let dir,fd,reserved=0,released=false,sealed=false;
    const release=()=>{
      if(released)return;released=true;
      try{if(fd!==undefined)closeSync(fd);}finally{
        try{if(dir)rmSync(dir,{recursive:true,force:true});}finally{reservedResults-=reserved;if(sealed)sealedResultsBytes-=reserved;wakeSpoolWaiters();}
      }
    };
    const check=()=>{if(outputClosed)throw outputClosed;if(performance.now()>=deadline)throw Error('RESULT_TIMEOUT');};
    try {
      check();dir=mkdtempSync(join(tmpdir(),'dsh-result-'));fd=openSync(join(dir,'data'),'wx+',0o600);
      const hash=createHash('sha256'),spool=Buffer.allocUnsafe(SPOOL_BLOCK);
      let buffered=0,sliceBytes=0,sliceNodes=0,sliceStart=performance.now();
      const flush=()=>{
        let at=0;
        while(at<buffered){check();const count=writeSync(fd,spool,at,buffered-at);
          if(!Number.isInteger(count)||count<=0||count>buffered-at)throw Error('RESULT_WRITE_FAILED');at+=count;
        }buffered=0;
      };
      for(const part of jsonParts(frame,budget)) {
        check();if(part.length>budget-reserved)throw Error('RESULT_TOO_LARGE');
        await reservePrepared(part.length,deadline);reserved+=part.length;hash.update(part);sliceNodes++;
        let at=0;
        while(at<part.length) {
          const count=Math.min(part.length-at,SPOOL_BLOCK-buffered,SPOOL_BLOCK-sliceBytes);
          part.copy(spool,buffered,at,at+count);buffered+=count;at+=count;sliceBytes+=count;
          if(buffered===SPOOL_BLOCK)flush();
          if(sliceBytes>=SPOOL_BLOCK||sliceNodes>=256||performance.now()-sliceStart>=4){
            await yieldOutputTurn();check();sliceBytes=0;sliceNodes=0;sliceStart=performance.now();
          }
        }
      }
      flush();check();nativeTiming.sample(14,frame,reserved);sealed=true;sealedResultsBytes+=reserved;return {fd,total:reserved,sha256:hash.digest('hex'),binding:resultBinding(frame),deadline,release};
    }catch(error){release();throw error;}
  }
  function readPrepared(s,buffer,length,position) {
    let at=0;
    while(at<length){if(performance.now()>=s.deadline)throw Error('RESULT_TIMEOUT');
      const count=readSync(s.fd,buffer,at,Math.min(SPOOL_BLOCK,length-at),position+at);
      if(!Number.isInteger(count)||count<=0||count>length-at)throw Error('RESULT_READ_FAILED');at+=count;
    }
  }
  async function sendPreparedSmall(s) {
    const line=Buffer.allocUnsafe(s.total+1);readPrepared(s,line,s.total,0);line[s.total]=10;
    if(performance.now()>=s.deadline)throw Error('RESULT_TIMEOUT');
    await sendPhysical(s.binding,null,null,line);
  }
  async function sendPreparedGroup(s) {
    let active=null,seq=0;
    try {
      if(performance.now()>=s.deadline)throw Error('RESULT_TIMEOUT');
      const common={type:'result_chunk',version:1,message:randomUUID().replaceAll('-',''),binding:s.binding};
      await sendPhysical({...common,phase:'begin',total:s.total,sha256:s.sha256});active=common;
      const block=Buffer.allocUnsafe(RESULT_BLOCK);
      for(let at=0;at<s.total;){const count=Math.min(RESULT_BLOCK,s.total-at);readPrepared(s,block,count,at);
        await sendPhysical({...common,phase:'data',seq,data:block.subarray(0,count).toString('base64')});seq++;at+=count;
      }
      if(performance.now()>=s.deadline)throw Error('RESULT_TIMEOUT');
      await sendPhysical({...common,phase:'end',seq});active=null;
    }catch(error){
      if(active&&!error.physicalFailure&&performance.now()<s.deadline+5000){
        const reason=error.message==='RESULT_TIMEOUT'?'request_timeout':'result_transfer_failed';
        try{await sendPhysical({...active,phase:'abort',seq,reason},s.deadline+5000);return;}
        catch(abortError){closeOutput(abortError);throw abortError;}
      }
      if(active||error.physicalFailure)closeOutput(error);
      throw error;
    }
  }
  function sendResult(frame,budget,deadline) {
    frame={...frame,attempt:1};let prepared;
    const preparation=prepareTail.then(()=>prepareResult(frame,budget,deadline));
    prepareTail=preparation.then(()=>{},()=>{});
    const task=preparation.then(s=>{
      prepared=s;nativeTiming.sample(12,frame,s.total);return s.total+1<=FRAME_LIMIT?queueNormal(()=>sendPreparedSmall(s)):queueGroup(()=>sendPreparedGroup(s));
    }).finally(()=>prepared?.release());
    resultTasks.add(task);task.then(()=>resultTasks.delete(task),()=>resultTasks.delete(task));return task;
  }
  async function sendShutdownReply(id) {
    flushText();await Promise.allSettled([...resultTasks]);await yieldOutputTurn();
    await send({type:'reply',id,ok:true,result:{stopped:true}});
  }
  function sendPhysical(frame,cleanupDeadline=null,snapshotDeadline=null,encoded=null) {
    if(outputClosed)throw outputClosed;
    cleanupDeadline=Math.min(cleanupDeadline??Infinity,performance.now()+30000);
    const line = encoded ?? JSON.stringify(frame) + '\n';
    const bytes=Buffer.byteLength(line);
    if (bytes > FRAME_LIMIT || outputBytes + bytes > STREAM_LIMIT) throw Error('FRAME_TOO_LARGE');
    nativeTiming.sample(6,frame,bytes);outputBytes+=bytes;if(outputStage==='idle')outputStage='queued';
    output = output.then(async () => {
      if(outputClosed)throw outputClosed;
      outputStage='write';nativeTiming.sample(8,frame,bytes);
      // Only an entirely unwritten read-only snapshot may be replaced. A write
      // already awaiting drain keeps the original physical cleanup contract.
      const physicalLine=snapshotDeadline!==null&&performance.now()>=snapshotDeadline
        ?JSON.stringify({type:'reply',id:frame.id,ok:false,error:'NATIVE_REQUEST_FAILED',code:'native_timeout'})+'\n':line;
      const accepted=process.stdout.write(physicalLine);nativeTiming.sample(9,frame,bytes);
      if (!accepted) {
        outputStage='drain';
        if(cleanupDeadline===null)await once(process.stdout,'drain');
        else {let timer;try{await Promise.race([once(process.stdout,'drain'),new Promise((_,reject)=>{
          timer=setTimeout(()=>{const e=Error('RESULT_CLEANUP_TIMEOUT');e.physicalFailure=true;reject(e);},Math.max(1,cleanupDeadline-performance.now()));
        })]);}finally{clearTimeout(timer);}}
      }
      nativeTiming.sample(10,frame,bytes);
    }).finally(()=>{outputBytes-=bytes;outputStage=outputBytes?'queued':'idle';});
    return output;
  }
  const registrationQueue = [];
  let registrationsInFlight = 0;
  function drainRegistrations() {
    while (!stopped && registrationQueue.length && registrationsInFlight < REGISTER_IN_FLIGHT && calls.size < HOST_LIMIT) {
      const {params,resolve,reject} = registrationQueue.shift();
      registrationsInFlight++;
      void runRegistration(params,resolve,reject);
    }
  }
  async function runRegistration(params,resolve,reject) {
    try {resolve(await host('python/register',params));}
    catch(error) {reject(error);}
    finally {
      registrationsInFlight--;
      drainRegistrations();
    }
  }
  function releaseHostSlot(id) {
    if (calls.delete(id) && registrationQueue.length) queueMicrotask(drainRegistrations);
  }
  function stopRegistrationAdmission() {
    stopped = true;
    for (const {reject} of registrationQueue.splice(0)) reject(Error('HOST_CLOSED'));
  }
  function registerPython(params) {
    if (stopped) return Promise.reject(Error('HOST_CLOSED'));
    if (registrationQueue.length >= REGISTER_WAIT_LIMIT) return Promise.reject(Error('HOST_CAPACITY'));
    return new Promise((resolve,reject) => {
      registrationQueue.push({params,resolve,reject});
      drainRegistrations();
    });
  }
  function host(method, params, signal, streaming = false) {
    signal?.throwIfAborted();
    if (calls.size >= HOST_LIMIT || (stopped && !['python/dispose','python/wait_dispose'].includes(method))) throw Error('HOST_CAPACITY');
    const id = ++sequence;
    let resolve, reject;
    const result = new Promise((yes,no) => {resolve=yes;reject=no;});
    // A streamed request reports failure via the iterator and the final envelope.
    result.catch(() => {});
    const state = {method,cap:resultScope.getStore()?.cap??null,abandoned:false,deadline:resultScope.getStore()?.deadline??performance.now()+300000,resolve, reject, queue: [], bytes: 0, total: 0, wake: null, done: false, error: null};
    const cancel = () => {
      if (!calls.has(id) || state.abandoned) return;
      state.abandoned=true;
      // Keep python binding/capacity through its physical terminal, including
      // late fragments. Logical cancellation cannot invalidate a shared pipe.
      if(method!=='python/invoke'){releaseHostSlot(id);if(resultReceiver.state?.binding.id===id)resultReceiver.close();}
      state.cleanup();
      state.error = Error('HOST_CANCELLED'); state.done = true; state.wake?.(); reject(state.error);
      send({type:'host_cancel',id,reason:sessions.get(params?.session_id)?.timedOut?'timeout':'cancelled'}).catch(() => {});
    };
    const budget=sessions.get(params?.session_id)?.runBudget;
    state.budget=budget;
    const finishBudget=budget && method==='interaction/request' && params.kind==='questions'?budget.wait():
      budget && ['model/stream','tool/invoke'].includes(method)?budget.work():null;
    state.cleanup = () => {signal?.removeEventListener('abort',cancel);finishBudget?.();};
    calls.set(id,state); signal?.addEventListener('abort',cancel,{once:true});
    send({type:'host_request',id,method,params}).catch(error => {
      releaseHostSlot(id); state.cleanup(); state.error=error;state.done=true;state.wake?.();reject(error);
    });
    if (!streaming) return result;
    return (async function* () {
      try {
        while (!state.done || state.queue.length) {
          signal?.throwIfAborted();
          if (state.queue.length) {const row=state.queue.shift();state.bytes-=row.bytes;yield row.chunk;continue;}
          await new Promise(wake => {state.wake=wake;}); state.wake=null;
        }
        if (state.error) throw state.error;
        await result;
      } finally {cancel();state.cleanup();}
    })();
  }
  ctx.provide('productPythonExecutor', {
    preflight: params => host('python/preflight',params),
    register: registerPython,
    dispose: async params => {
      let receipt;
      try {receipt=await host('python/dispose',params);}
      catch {return host('python/wait_dispose',params);}
      return receipt?.disposed===true?receipt:host('python/wait_dispose',params);
    },
    invoke: params => host('python/invoke',params),
    cancel: ticket => host('python/cancel',{ticket}),
    activity: () => host('python/activity',{})
  });
  const unregisterModel = modelsEnabled ? await installPlatformStream(ctx, {anchor: config.anchor,
    imageRequestPricing() {
      const caps=capacityScope.getStore()?.capabilities;
      if(!caps?.source?.startsWith('dsh:deepseek-official/')||!caps.input_modalities?.includes('image'))return undefined;
      // The product transport sends normalized inline bytes without provider file
      // projection; price their actual admitted dimensions with the public SDK grid.
      return {priceImages:images=>images.map(({attachment:ref,offloaded})=>{
        if(offloaded)throw Error('MODEL_BUDGET_UNAVAILABLE');
        return {visualTokens:deepSeekImageTokens(ref.width,ref.height),text:''};
      })};
    },
    model: {id:'frozen',name:'Platform model'},
    resolveModel() {
      const scope=capacityScope.getStore(),capacity=scope?.capacity,limits=scope?.limits;
      return {provider:'product-platform',id:'frozen',name:'Platform model',
        ...(scope?.capabilities?.input_modalities?{inputModalities:scope.capabilities.input_modalities}:{}),
        ...(limits?.reasoning_effort?{reasoning:{efforts:[{id:limits.reasoning_effort,name:limits.reasoning_effort}],defaultEffort:limits.reasoning_effort}}:{}),
        ...(capacity ? {context:{contextWindow:limits?.context_budget??capacity.context_window},
          ...((limits?.max_output??capacity.default_max_tokens) ? {defaultMaxTokens:limits?.max_output??capacity.default_max_tokens} : {})} : {})};
    },
    async *stream(options) {
      const state = sessions.get(String(options.sessionId));
      if (!state?.running) throw Error('MODEL_SCOPE_CLOSED');
      const purpose=options.purpose==='compaction'?'compaction':'ordinary';
      if(state.compactionFailed || state.streamFailed){state.failureCode??='native_compaction_failed';throw Error('R4_COMPACTION_FAILED_STOP');}
      if(purpose==='compaction') {
        if(state.compactionCalls>=1)throw Error('R4_COMPACTION_LIMIT');
        state.compactionCalls++;
      } else {
        const scope=capacityScope.getStore(),capacity=scope?.capacity,limits=scope?.limits;
        const reserve=options.maxTokens??limits?.max_output??capacity?.default_max_tokens??0;
        if(capacity && ctx.tokenMeter.measure(state.handle.agent.session).totalTokens+reserve>(limits?.context_budget??capacity.context_window)) {
          state.failureCode='native_context_limit';throw Error('R4_CONTEXT_HARD_LIMIT');
        }
        if (++state.rounds > state.maxRounds) throw Error('MODEL_SCOPE_CLOSED');
      }
      await send({type:'event',session_id:String(options.sessionId),event:
        {type:purpose==='compaction'?'compaction_attempt':'model_attempt',round:state.rounds}});
      try {
        const scope=capacityScope.getStore();
        const messages=await Promise.all(options.messages.map(async message=>({...message,content:await Promise.all(message.content.map(async block=>{
          if(block.type!=='image')return block;
          if(!scope?.limits?.allow_images||!ctx.get('attachments'))throw Error('MODEL_INPUT_DISABLED');
          const stored=await ctx.attachments.readImage(block.attachment,options.signal);
          return {type:'image',data:Buffer.from(stored.data).toString('base64'),mimeType:stored.ref.mediaType};
        }))})));
        const request=toOpenAI({...options,messages,...scope?.limits?.max_output?{maxTokens:Math.min(options.maxTokens??scope.limits.max_output,scope.limits.max_output)}:{},...scope?.limits?.reasoning_effort?{reasoningEffort:scope.limits.reasoning_effort}:{}});
        let budget_receipt;
        if(scope?.limits?.context_budget!==undefined){
          if(messages.some(m=>m.content.some(b=>b.type==='image')) && !scope.capabilities?.source?.startsWith('dsh:deepseek-official/'))throw Error('MODEL_BUDGET_UNAVAILABLE');
          const measurement=ctx.tokenMeter.measure(state.handle.agent.session);
          const reserve=request.max_tokens??scope.capacity?.default_max_tokens;
          if(!Number.isSafeInteger(reserve)||reserve<=0)throw Error('MODEL_BUDGET_UNAVAILABLE');
          if(measurement.totalTokens+reserve>scope.limits.context_budget)throw Error('R4_CONTEXT_HARD_LIMIT');
          budget_receipt={basis:'dsh-native-'+(measurement.baseline.kind==='usage'?'usage':'estimated'),input_tokens:measurement.totalTokens,output_reserve:reserve,total_tokens:measurement.totalTokens+reserve,
            policy_hash:scope.limits.policy_hash,policy_revision:scope.limits.policy_revision,native_source_version:scope.capacity.native_source_version};
        }
        for await (const chunk of host('model/stream',{session_id:String(options.sessionId),
            body:request,purpose,...budget_receipt?{budget_receipt}:{}},options.signal,true)) {
          await output;
          if(chunk.type==='finish') {
            if(['error','aborted'].includes(chunk.reason?.kind)) {
              state.streamFailed=true;if(purpose==='compaction'){state.compactionFailed=true;state.failureCode='native_compaction_failed';}
            }
          }
          yield chunk;
        }
      } catch(error) {
        state.streamFailed=true;if(purpose==='compaction'){state.compactionFailed=true;state.failureCode='native_compaction_failed';}
        throw error;
      }
    }}) : (()=>{});
  async function dispatch(method, p) {
    if(!modelsEnabled && (method.startsWith('session/') || method.startsWith('model/')))throw Object.assign(Error('MODELS_UNAVAILABLE'),{code:'native_models_unavailable'});
    if(method==='session/exists') {
      if(!validId(p.session_id))throw Error('INVALID_SESSION');
      return {exists:!!await ctx.sessionPersistence.stat(p.session_id,{})};
    }
    if (method === 'session/fork') {
      const source=p.source_session_id, child=p.session_id, boundary=p.last_seq;
      if(!validId(source)||!validId(child)||source===child
        ||![p.turn,p.first_seq,boundary].every(n=>Number.isSafeInteger(n)&&n>=0)
        ||p.first_seq>boundary)throw Error('INVALID_FORK_BOUNDARY');
      if(opening.has(source)||opening.has(child)||sessions.get(source)?.running||sessions.has(child))throw Error('SESSION_BUSY');
      opening.add(source);opening.add(child);
      try {
        if(await ctx.sessionPersistence.stat(child,{}))throw Error('FORK_TARGET_EXISTS');
        const live=sessions.get(source);
        if(live)await ctx.sessions.flush(live.handle.agent.session);
        const reader=await ctx.sessionPersistence.open(source,'read');
        let events,cwd;
        try {({events}=await reader.read(0,boundary+1));cwd=reader.header.cwd;}
        finally {await reader.close();}
        const first=events[p.first_seq],last=events[boundary];
        if(events.length!==boundary+1||events.some((e,i)=>e.seq!==i)
          ||first?.type!=='turn/start'||last?.type!=='turn/end'
          ||first.data?.turn!==p.turn||last.data?.turn!==p.turn||last.data?.reason?.kind!=='completed')throw Error('INVALID_FORK_BOUNDARY');
        const seed=buildForkSeed(events,boundary);
        const handle=await openAgent(ctx,{sessionId:child,meta:{cwd,parentSession:source,isSeeded:true},
          seed,inheritedEventCount:events.length,agentOptions:{provider:'product-platform',model:'frozen'}});
        await handle.dispose();
        const persisted=await ctx.sessionPersistence.open(child,'read');
        try {
          const saved=await persisted.read();
          if(persisted.header.parentSession!==source||persisted.header.isSeeded!==true
            ||persisted.inheritedEventCount!==events.length||JSON.stringify(saved.events)!==JSON.stringify(seed))throw Error('FORK_PERSISTENCE_UNCONFIRMED');
        } finally {await persisted.close();}
        return {session_id:child,source_session_id:source,boundary_seq:boundary,persisted:true};
      } finally {opening.delete(source);opening.delete(child);}
    }
    if (method === 'session/open') {
      if (!validId(p.session_id) || typeof p.restore !== 'boolean' || sessions.has(p.session_id) || opening.has(p.session_id)) throw Error('INVALID_SESSION');
      opening.add(p.session_id);
      const state = {running:false,rounds:0,maxRounds:0};
      try {
        state.handle = await openAgent(ctx,{sessionId:p.session_id,restore:p.restore,meta:{cwd:p.cwd},
          agentOptions:{provider:'product-platform',model:'frozen'},setup: a => {
            state.context=a;
            a.systemPrompt.section({
              name:'harness:identity',
              order:a.systemPrompt.getSectionOrder('HARNESS_IDENTITY'),
              text:'你是 Moss Agent 的数字员工助手。被问到身份时，用 Moss Agent 和当前职责介绍自己。日常业务直接作答，不主动介绍底层框架，也不用框架、工具或模型名自称。涉及上游来源或许可时，引导查阅随附的 MIT 声明。',
            });
            state.resetInteractions=installInteractionAnswerer(a,state,host);
            a.tools.guard(exec => {
              const interactionDenied=state.resetInteractions.check(exec);
              if(interactionDenied)return interactionDenied;
              if(state.allowed?.has(exec.name))return undefined;
              if(state.running && !exec.signal.aborted && validId(exec.callId) && state.withdrawn?.has(exec.name)
                && (state.withdrawnRound===null || state.withdrawnRound===state.rounds)) {
                state.withdrawnRound=state.rounds;
                return withdrawnFeedback;
              }
              return 'TOOL_NOT_ALLOWED';
            });
            a.on('system-prompt/assemble',async(_assembly,context,next)=>{
              const assembled=await next();
              const names=new Set(a.tools.schemas(context.scope,context.toolSet).map(tool=>tool.name));
              return {...assembled,sections:assembled.sections.filter(section=>
                !Object.hasOwn(sectionTools,section.name)||sectionTools[section.name].every(name=>names.has(name)))};
            });
            a.on('agent/error', event => {state.failed=true;});
            // Public error boundary consumes recovery: no overflow re-dispatch.
            a.on('agent/request-error', async () => undefined);
            a.on('session/event',(session,event)=>{
              if(!state.running || String(session.id)!==p.session_id)return;
              if(state.interactions) {
                const plan=nativePlan(event);
                if(plan)send({type:'event',session_id:p.session_id,event:plan}).catch(()=>{state.handle.agent.cancel({kind:'user'});});
              }
              const fact={type:'native_event',event_type:event.type,seq:event.seq};
              for(const key of ['turn','step'])if(Number.isSafeInteger(event.data?.[key]))fact[key]=event.data[key];
              const range=event.data?.shadowedRange??event.surfaceOp;
              const start=range?.start??range?.startSeq,end=range?.end??range?.endSeq;
              if(Number.isSafeInteger(start)&&Number.isSafeInteger(end))fact.source_range={start,end};
              const messageId=event.data?.message?.id??event.data?.id;
              if(typeof messageId==='string'&&messageId.length<=200)fact.message_id=messageId;
              send({type:'event',session_id:p.session_id,event:fact}).catch(()=>{state.handle.agent.cancel({kind:'user'});});
            });
            a.on('agent/assistant-stream',({frame}) => {
              if (state.running && frame.type==='chunk') {
                const event = frame.chunk.type==='text-delta' ? {type:'chunk',text:frame.chunk.text} :
                  {type:'native_chunk',chunk:frame.chunk};
                send({type:'event',session_id:p.session_id,event}).catch(() => {state.handle.agent.cancel({kind:'user'});});
              }
            });
          }});
        if(p.restore) {
          try {
            if(await ctx.workingDirectory.ensure(state.handle.agent)!==p.cwd)
              throw Object.assign(Error('WORKSPACE_CHANGED'),{code:'native_workspace_changed'});
            await retireUnboundedInstructions(state.handle.agent);
          }
          catch(error) {await state.handle.dispose();throw error;}
        }
        sessions.set(p.session_id,state);
        return {session_id:p.session_id};
      } finally {opening.delete(p.session_id);}
    }
    if (method === 'session/prompt') {
      const state = sessions.get(p.session_id);
      const command=p.command;
      if(command!==undefined && (!command || typeof command!=='object' || Array.isArray(command)
        || !modeCommands.has(command.id) || Object.keys(command).some(k=>!['id','objective'].includes(k))
        || (command.id==='goal' && (typeof command.objective!=='string'||!command.objective.trim()))))throw Error('INVALID_COMMAND');
      if (!state || state.running || !(typeof p.text==='string'&&(p.text||command) || Array.isArray(p.text)&&p.text.length) || !Array.isArray(p.tools)
        || p.tools.length>128 || !Number.isInteger(p.max_rounds) || p.max_rounds<1 || p.max_rounds>128
        || p.check_delivery!==undefined
        || (p.native_interactions!==undefined && typeof p.native_interactions!=='boolean')
        || !Number.isInteger(p.timeout_ms) || p.timeout_ms<1 || p.timeout_ms>3600000) throw Error('INVALID_PROMPT');
      const capacity=p.model_capacity;
      if(capacity!==undefined && (!capacity || typeof capacity!=='object' || Array.isArray(capacity)
        || Object.keys(capacity).some(k=>!['context_window','default_max_tokens','native_source_version'].includes(k))
        || !Number.isSafeInteger(capacity.context_window) || capacity.context_window<=0
        || typeof capacity.native_source_version!=='string' || !/^native-v1:[a-f0-9]{64}$/.test(capacity.native_source_version)
        || (capacity.default_max_tokens!==undefined && (!Number.isSafeInteger(capacity.default_max_tokens)||capacity.default_max_tokens<=0))))throw Error('INVALID_CAPACITY');
      const frozenCapacity=capacity===undefined?undefined:Object.freeze({...capacity});
      const capabilities=modelCapabilities(p.model_capabilities);
      const limits=executionLimits(p.execution_limits,{...capacity,model_capabilities:capabilities});
      let content=typeof p.text==='string'?[{type:'text',text:p.text}]:p.text;
      if(p.text)translateRequest({messages:[{role:'user',content}]},{provider:'deepseek-official',model:'frozen'});
      const image=content.some(b=>b.type==='image_url');
      if(limits && (image?!limits.allow_images:!limits.allow_text))throw Error('MODEL_INPUT_DISABLED');
      if(image){if(!limits?.allow_images||!ctx.get('attachments'))throw Error('MODEL_INPUT_DISABLED');
        content=await ctx.attachments.admitPromptContent(content.map(b=>b.type==='text'?b:{type:'image',mediaType:b.image_url.url.slice(5,b.image_url.url.indexOf(';')),data:b.image_url.url.split(',')[1]}));
      }

      const definitions = p.tools.map(t => t?.type==='function' ? t.function : null);
      const names=definitions.map(f=>f?.name);
      if (names.some(n=>!validId(n)||['shell','run_code','exec','write_file','spawn_agent'].includes(n)) || new Set(names).size!==names.length) throw Error('INVALID_TOOLS');
      const currentGoal=ctx.goals.get(state.handle.agent);
      const goalEnabled=command?.id==='goal'||command?.id==='goal-resume'||
        (currentGoal?.phase==='active'&&currentGoal.activation==='armed');
      const nativeNames=[...(p.native_interactions===true?nativeInteractionTools:[]),...(goalEnabled?goalTools:[])].filter(name=>ctx.tools.get(name)!==undefined);
      if(names.some(name=>nativeNames.includes(name)||(p.native_interactions===true&&name==='ask_user_question')))throw Error('INVALID_TOOLS');
      const agent=state.handle.agent, cleanups=[];
      const history=agent.session.snapshotEvents(),before=history.length;
      const withdrawn=new Set();
      for(const event of history) {
        if(event.type!=='assistant/message' || !Array.isArray(event.data?.message?.content))continue;
        for(const block of event.data.message.content)
          if(block.type==='tool-call' && withdrawnCandidates.has(block.name) && !names.includes(block.name))
            withdrawn.add(block.name);
      }
      state.withdrawn=withdrawn;state.withdrawnRound=null;
      state.interactions=p.native_interactions===true;state.resetInteractions();
      state.running=true;state.allowed=new Set([...names,...nativeNames]);state.failed=false;state.timedOut=false;state.rounds=0;state.maxRounds=p.max_rounds;state.compactionCalls=0;state.compactionFailed=false;state.streamFailed=false;state.failureCode=null;
      state.commandAbort=new AbortController();
      state.cancelled=false;
      state.runBudget=executionTimer(p.timeout_ms,()=>{state.timedOut=true;state.commandAbort.abort();ctx.goals.disarm(agent);agent.cancel({kind:'user'});});
      const modeState=()=>({plan:ctx.planMode.get(agent),goal:ctx.goals.get(agent)??null});
      let commandResult,commandText='';
      try {
        // SDK base composes the question service, but not the model-facing ask
        // tool. Mount the installed official consumer into this agent's scoped
        // lifecycle for this prompt only; never copy its schema or implementation.
        if(state.interactions && ctx.tools.get('ask_user_question')===undefined) {
          const fiber=await state.context.plugin(askUserTool,{mode:'legacy'});
          cleanups.push(()=>fiber.dispose());
          // Scoped tools are not in the global restriction list, but still
          // require authorization in this prompt's execution guard.
          state.allowed.add('ask_user_question');
        }
        // The public restriction applies only to globals, not scoped registrations.
        cleanups.push(state.context.tools.restrict({allow:nativeNames}));
        for(const f of definitions) cleanups.push(state.context.tools.register({name:f.name,description:f.description??'',
          parameters:f.parameters??{type:'object'},output:{schema:{},render:(_args,value)=>[{type:'text',text:typeof value==='string'?value:JSON.stringify(value)}]},
          // The platform already supplies a bounded complete public projection.
          // Preserve its canonical successful value after generic spill policies;
          // policy failures remain authoritative and are never turned into success.
          finalizeContent:(_exec,result)=>result.isError?undefined:[{type:'text',text:typeof result.value==='string'?result.value:JSON.stringify(result.value)}],
          execute:async(args,exec)=>host('tool/invoke',{session_id:p.session_id,name:f.name,args},exec.signal)}));
        if(p.system)cleanups.push(state.context.systemPrompt.section({name:'platform:instruction',order:0,text:p.system}));
        await capacityScope.run({capacity:frozenCapacity,limits,capabilities},async()=>{
          if(command) {
            if(command.id.startsWith('plan-')) {
              ctx.planMode.set(agent,command.id==='plan-on');
              commandResult={kind:'success'};
              commandText=command.id==='plan-on'?'计划模式已开启。':'计划模式已关闭。';
            } else if(command.id==='goal') {
              const current=ctx.goals.get(agent);
              if(current && current.phase!=='complete') {
                const edited=ctx.goals.edit(agent,{id:current.id,revision:current.revision},{objective:command.objective});
                if(edited.roundsStarted>=edited.maxGoalRounds) {
                  commandResult={kind:'error'};commandText='目标已更新，但原目标轮次额度已用尽，未继续执行。请清除后明确设定新目标。';
                } else {
                  if(edited.phase!=='active'||edited.activation!=='armed')ctx.goals.resume(agent,{id:edited.id,revision:edited.revision});
                  commandResult={kind:'success'};commandText='目标已更新。';
                }
              } else {
                ctx.goals.create(agent,{objective:command.objective,maxGoalRounds:p.max_rounds});
                commandResult={kind:'success'};commandText='目标已设定。';
              }
            } else {
              const line=command.id==='compact'?'/compact':'/goal '+command.id.slice(5);
              let receipt;
              try {receipt=await ctx.commands.execute(agent,line,[],state.commandAbort.signal);}
              catch(error) {if(!state.commandAbort.signal.aborted)throw error;receipt={result:{kind:'error'}};}
              commandResult=receipt?.result;
              if(!commandResult)throw Error('NATIVE_COMMAND_UNAVAILABLE');
              commandText=command.id==='compact'?(commandResult.kind==='success'?
                (commandResult.sourceEventSeq===undefined?'当前没有需要压缩的历史。':'上下文已整理。'):
                '上下文整理未完成，请查看执行记录；尚未继续正文。'):
                (commandResult.kind==='success'?({'goal-pause':'目标已暂停。','goal-resume':'目标已继续。','goal-clear':'目标已清除。'}[command.id]):'目标操作未完成，请核对当前目标状态。');
            }
            await ctx.sessions.flush(agent.session);
            await send({type:'event',session_id:p.session_id,event:{type:'native_state',...modeState()}});
            if(commandResult.kind!=='success')await send({type:'event',session_id:p.session_id,event:{type:'native_command_error',text:commandText}});
            if(commandResult.kind!=='success')return;
          }
          if(content.some(b=>b.type!=='text'||b.text))agent.followup(createUserMessage({content,source:{kind:'user'}}));
          // Observe official goal-driver quiescence; only the SDK schedules rounds.
          await new Promise((resolve,reject)=>{
            const disposers=[];
            const check=()=>{
              try {
                const goal=ctx.goals.get(agent);
                if(agent.status!=='idle'||(goal?.phase==='active'&&goal.activation==='armed'))return;
                for(const dispose of disposers)dispose();resolve();
              } catch(error) {for(const dispose of disposers)dispose();reject(error);}
            };
            disposers.push(ctx.on('agent/status',({agent:changed})=>{if(changed===agent)queueMicrotask(check);}));
            disposers.push(ctx.on('goal/changed',({agent:changed})=>{if(changed===agent)queueMicrotask(check);}));
            disposers.push(ctx.on('goal/activation-changed',({sessionId})=>{if(String(sessionId)===p.session_id)queueMicrotask(check);}));
            check();
          });
        });
        const events=agent.session.snapshotEvents().slice(before);
        const end=events.findLast(e=>e.type==='turn/end')?.data.reason?.kind;
        const final=events.findLast(e=>e.type==='assistant/message')?.data.message;
        const text=final?.content.filter(b=>b.type==='text').map(b=>b.text).join('')||commandText;
        const goal=ctx.goals.get(agent);
        const unfinishedGoal=goalEnabled&&(!command||['goal','goal-resume'].includes(command.id))&&goal&&goal.phase!=='complete';
        const status=state.timedOut?'timeout':state.cancelled||end==='aborted'?'cancelled':state.failed?'failed':
          commandResult?.kind==='error'?'failed':unfinishedGoal?'incomplete':end===undefined&&commandResult?.kind==='success'?'completed':
          end!=='completed'?'incomplete':!text?'empty':'completed';
        const goalError=unfinishedGoal?(goal.blockedReason?.code==='round-limit'?'native_goal_round_limit':'native_goal_incomplete'):null;
        if(status==='incomplete'&&goalError)await send({type:'event',session_id:p.session_id,event:{type:'native_command_error',
          text:goalError==='native_goal_round_limit'?'目标尚未完成，已达到本目标轮次上限并停止。':'目标尚未完成，已停止继续执行，请查看目标状态。'}});
        if(command && status==='completed')await ctx.sessions.flush(agent.session);
        const native_state=modeState();
        await send({type:'event',session_id:p.session_id,event:{type:'native_state',...native_state}});
        return {ok:status==='completed',session_id:p.session_id,status,output:text,native_state,rounds:state.rounds,compaction_calls:state.compactionCalls,capacity_known:frozenCapacity!==undefined,error:status==='failed'?(state.failureCode??'native_loop_failed'):status==='incomplete'?goalError:null,engine:'dsh-agent-loop@0.2.2-rc.5'};
      } finally {ctx.goals.disarm(agent);state.commandAbort.abort();state.runBudget.close();state.runBudget=null;for(const dispose of cleanups.reverse())await dispose();state.running=false;state.allowed=new Set();
        state.resetInteractions();state.interactions=false;
        state.withdrawn.clear();state.withdrawnRound=null;}
    }
    if (method==='session/cancel') {
      const state=sessions.get(p.session_id);if(!state)throw Error('INVALID_SESSION');
      if(p.reason!==undefined&&!['cancelled','timeout'].includes(p.reason))throw Error('INVALID_CANCEL');
      if(p.reason==='timeout')state.timedOut=true;
      else state.cancelled=true;
      state.commandAbort?.abort();ctx.goals.disarm(state.handle.agent);
      state.handle.agent.cancel({kind:'user'});return {accepted:true};
    }
    if(method==='session/state') {
      if(!validId(p.session_id))throw Error('INVALID_SESSION');
      if(!sessions.has(p.session_id)) {
        const persisted=await dispatch('session/exists',{session_id:p.session_id});
        if(!persisted.exists)return {available:true,exists:false,plan:{active:false},goal:null};
        await dispatch('session/open',{session_id:p.session_id,restore:true,cwd:p.cwd});
      }
      const state=sessions.get(p.session_id);
      return {available:true,exists:true,plan:ctx.planMode.get(state.handle.agent),goal:ctx.goals.get(state.handle.agent)??null};
    }
    if (method==='session/history') {
      const state=sessions.get(p.session_id);if(!state)throw Error('INVALID_SESSION');
      const all=state.handle.agent.session.snapshotEvents();
      const offset=p.offset??0,limit=p.limit??64,boundary=p.snapshot_seq??(all.at(-1)?.seq??0);
      if(!Number.isSafeInteger(offset)||offset<0||!Number.isSafeInteger(limit)||limit<1||limit>128
        || !Number.isSafeInteger(boundary)||boundary<0)throw Error('INVALID_HISTORY_PAGE');
      const frozen=all.filter(event=>event.seq<=boundary),events=frozen.slice(offset,offset+limit);
      return {session_id:p.session_id,events,offset,snapshot_seq:boundary,
        next_offset:offset+events.length<frozen.length?offset+events.length:null};
    }
    if(method==='session/close') {
      const state=sessions.get(p.session_id);if(!state||state.running)throw Error('SESSION_BUSY');
      await state.handle.dispose();sessions.delete(p.session_id);return {closed:true};
    }
    const governance=ctx.get('productCordisGovernance');
    if(method==='startup/settle'&&governance)return governance.settleStartup(p);
    if(method==='governance/snapshot'&&governance)return snapshotTurn(governance);
    if(method==='governance/registrations'&&governance)return snapshotTurn(governance,()=>governance.registrations(p),'registrations');
    if(method==='governance/preview'&&governance)return governance.preview(p.request,p.owner_key);
    if(method==='governance/apply'&&governance)return governance.apply(p.request,p.owner_key);
    if(method==='governance/append-approved-entries'&&governance)return governance.appendApprovedEntries(p);
    if(method==='governance/evolve-approved-entries'&&governance)return governance.evolveApprovedEntries(p);
    if(method==='python/invoke'&&governance)return governance.invoke(p);
    if(method==='peer/bindings'&&governance)return governance.peerBindings(p);
    throw Error('UNKNOWN_METHOD');
  }
  let requests=0;
  const resultReceiver=new ResultReceiver(bound=>bound.type==='host_reply'&&calls.get(bound.id)?.method==='python/invoke'?calls.get(bound.id).cap:null,
    ()=>performance.now()+300000);
  async function frame(f) {
    try {
      if(resultReceiver.state&&f.type==='result_chunk'&&(f.message!==resultReceiver.state.message||JSON.stringify(f.binding)!==JSON.stringify(resultReceiver.state.binding)))throw Error('INVALID_RESULT_CHUNK');
      f=resultReceiver.accept(f);
    } catch(error) {fail('result_receiver',error);return;}
    if(f===null)return;
    if(f.type==='host_chunk'||f.type==='host_reply') {
      const state=calls.get(f.id);if(!state)return;
      if(f.type==='host_chunk') {
        const bytes=Buffer.byteLength(JSON.stringify(f.chunk));state.bytes+=bytes;state.total+=bytes;
        if(state.bytes>STREAM_LIMIT||state.total>STREAM_LIMIT)throw Error('STREAM_TOO_LARGE');
        state.queue.push({chunk:f.chunk,bytes});state.wake?.();return;
      }
      if(state.abandoned){releaseHostSlot(f.id);state.cleanup();return;}
      nativeTiming.sample(4,f);
      if(f.execution_budget!==undefined)state.budget?.select(f.execution_budget);
      releaseHostSlot(f.id);state.cleanup();state.done=true;
      nativeTiming.sample(5,f);
      if(f.ok===true)state.resolve(f.result);else {
        state.error=Error('HOST_REQUEST_FAILED');
        if(state.method==='python/invoke'&&f.error==='HOST_PERMISSION_DENIED'&&f.permission_denied===1)permissionDenials.add(state.error);
        state.reject(state.error);
      }
      state.wake?.();return;
    }
    if(f.type!=='request'||!Number.isSafeInteger(f.id)||typeof f.method!=='string')throw Error('INVALID_FRAME');
    if(shuttingDown) {
      if(f.method==='shutdown')await sendShutdownReply(f.id);
      else await send({type:'reply',id:f.id,ok:false,error:'NATIVE_REQUEST_FAILED',code:'NATIVE_REQUEST_FAILED'});
      return;
    }
    if(requests>=32) {
      await send({type:'reply',id:f.id,ok:false,error:'NATIVE_REQUEST_FAILED',code:'NATIVE_REQUEST_FAILED'});
      return;
    }
    if(f.method==='shutdown') {
      if([...sessions.values()].some(s=>s.running))throw Error('SESSION_BUSY');
      shuttingDown=true;stopRegistrationAdmission();
      await sendShutdownReply(f.id);
      // Other fibers still require this same input reader for python/dispose replies.
      try {await ctx.root.fiber.dispose();}
      finally {detachInput();process.stdin.pause();}
      return;
    }
    requests++;inputStage='dispatch';
    const diagnosticMethod=diagnosticMethods.has(f.method)?f.method:'unknown';
    activeMethods.set(diagnosticMethod,(activeMethods.get(diagnosticMethod)??0)+1);
    let finishSnapshot=null;
    const snapshotFinished=isSnapshotRead(f.method)?new Promise(resolve=>{finishSnapshot=resolve;}):null;
    try {
      const cap=f.result_chunks===1&&f.method==='python/invoke'&&Number.isSafeInteger(f.result_bytes)&&f.result_bytes>0&&f.result_bytes<=RESULT_CAP?f.result_bytes:null;
      const inherited=f.method==='python/invoke'&&f.execution_inherit===1;
      const remaining=inherited&&f.result_timeout_ms===null?Infinity:Number.isSafeInteger(f.result_timeout_ms)&&f.result_timeout_ms>0?f.result_timeout_ms:300000;
      await resultScope.run({cap,snapshot:isSnapshotRead(f.method),snapshotFinished,deadline:performance.now()+(inherited?remaining:Math.min(300000,remaining))},async()=>{nativeTiming.sample(2,f);const result=await dispatch(f.method,f.params??{});nativeTiming.sample(3,f);await send({type:'reply',id:f.id,ok:true,result});});
    }
    catch(error) {if(error.physicalFailure)throw error;await send({type:'reply',id:f.id,ok:false,error:'NATIVE_REQUEST_FAILED',
      code:isSnapshotRead(f.method)&&error===snapshotQueueExpired?'native_timeout':f.method==='python/invoke'&&permissionDenials.has(error)?'forbidden':(!modelsEnabled && error?.code==='native_models_unavailable')||
        (f.method==='session/open'&&error?.code==='native_workspace_changed')||
        (f.method.startsWith('governance/')&&managementErrors.has(error?.code))?error.code:'NATIVE_REQUEST_FAILED'});}
    finally {finishSnapshot?.();nativeTiming.sample(15,f);requests--;const count=activeMethods.get(diagnosticMethod)-1;if(count)activeMethods.set(diagnosticMethod,count);else activeMethods.delete(diagnosticMethod);inputStage=requests?'dispatch':'idle';}
  }
  let firstFailure=false;
  const failureCodes=new Set(['INVALID_FRAME','INVALID_RESULT_CHUNK','RESULT_CAPACITY','FRAME_TOO_LARGE',
    'RESULT_CLEANUP_TIMEOUT','STREAM_TOO_LARGE','INVALID_EXECUTION_BUDGET','EXECUTION_BUDGET_FROZEN','RESULT_TIMEOUT']);
  const fail = (stage,error=null) => {
    if(firstFailure)return;firstFailure=true;
    const errorType=error===null?'none':error instanceof SyntaxError?'SyntaxError':error instanceof TypeError?'TypeError':
      error instanceof RangeError?'RangeError':error instanceof Error?'Error':'unknown';
    const code=stage==='input_json'?'INVALID_JSON':stage==='stream_end'?'INPUT_ENDED':
      error instanceof Error&&failureCodes.has(error.message)?error.message:'UNCLASSIFIED';
    try {process.stderr.write('DSH_NATIVE_FIRST_FAIL '+JSON.stringify({schema_version:1,stage,code,error_type:errorType,
      pending_requests:requests,pending_host:calls.size,sessions:sessions.size,buffer_bytes:buffer.length})+'\n');} catch {}
    resultReceiver.close();
    stopRegistrationAdmission();for(const s of sessions.values())s.handle.agent.cancel({kind:'user'});
    for(const s of calls.values()){s.error=Error('HOST_CLOSED');s.done=true;s.cleanup();s.reject(s.error);s.wake?.();}calls.clear();
    detachInput();ctx.root.fiber.dispose().catch(()=>{});process.stdin.pause();
  };
  const data = chunk => {
    try {
      buffer=Buffer.concat([buffer,chunk]);let at;
      while((at=buffer.indexOf(10))>=0){
        if(at>FRAME_LIMIT){fail('input_frame',Error('FRAME_TOO_LARGE'));return;}
        const raw=buffer.subarray(0,at);buffer=buffer.subarray(at+1);let parsed;
        inputStage='parsing';nativeTiming.sample(0,null,raw.length);
        try {parsed=JSON.parse(raw.toString('utf8'));} catch(error) {fail('input_json',error);return;}
        nativeTiming.sample(1,parsed,raw.length);frame(parsed).catch(error=>fail('frame_dispatch',error));
      }
      if(buffer.length>FRAME_LIMIT)fail('input_frame',Error('FRAME_TOO_LARGE'));
      inputStage=requests?'dispatch':'idle';
    } catch(error) {fail('input_frame',error);}
  };
  const timeoutProbe=()=>{if(timeoutProbeSent||shuttingDown)return;timeoutProbeSent=true;try{process.stderr.write('DSH_NATIVE_TIMEOUT_STATE '+JSON.stringify({schema_version:1,input:inputStage,output:outputStage,requests,host_calls:calls.size,sessions:sessions.size,output_bytes:outputBytes,result_reserved:reservedResults,active_methods:Object.fromEntries(activeMethods)})+'\n');for(const line of nativeTiming.lines())process.stderr.write('DSH_NATIVE_CHAIN_TIMING '+line+'\n');}catch{}};
  process.on('SIGUSR2',timeoutProbe);
  const inputEnded=()=>{if(!shuttingDown)fail('stream_end');};
  function detachInput() {process.stdin.off('data',data);process.stdin.off('end',inputEnded);}
  process.stdin.on('data',data);process.stdin.once('end',inputEnded);
  yield async () => {
    process.off('SIGUSR2',timeoutProbe);
    stopRegistrationAdmission();if(!shuttingDown)detachInput();
    for(const state of sessions.values())await state.handle.dispose();sessions.clear();unregisterModel();
  };
  await send({type:'ready',schema_version:1,result_chunks:1,timeout_probe:1,engine:'dsh-agent-loop@0.2.2-rc.5'});
}
