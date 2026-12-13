import {createRuntime,ENGINE} from './client.mjs';
const LIMIT=4*1024*1024,MAX_FRAMES=512;
let frames=0,buffer=Buffer.alloc(0),runtime,started=false,closed=false;
const abort=new AbortController(),pending=new Map();let seq=0;
function send(frame){const line=JSON.stringify(frame)+'\n';if(Buffer.byteLength(line)>LIMIT)throw new Error('FRAME_TOO_LARGE');process.stdout.write(line);}
function rpc(kind,data,signal){
  if(signal.aborted)return Promise.reject(new Error('CANCELLED'));
  const id=++seq;
  return new Promise((resolve,reject)=>{
    const cancel=()=>{pending.delete(id);send({type:'rpc_cancel',id});reject(new Error('CANCELLED'));};
    pending.set(id,{resolve:v=>{signal.removeEventListener('abort',cancel);resolve(v);},reject:e=>{signal.removeEventListener('abort',cancel);reject(e);}});
    signal.addEventListener('abort',cancel,{once:true});send({type:'rpc',id,kind,...data});
  });
}
async function start(frame){
  if(started)throw new Error('ALREADY_STARTED');started=true;
  if(!Array.isArray(frame.messages)||!Array.isArray(frame.tools)||!Number.isInteger(frame.max_rounds)||frame.max_rounds<1||frame.max_rounds>128)throw new Error('INVALID_INIT');
  const deadline=setTimeout(()=>abort.abort(new Error('TIMEOUT')),frame.timeout_ms);
  try{
    runtime=await createRuntime(process.argv[2]);
    const result=await runtime.run({messages:frame.messages,tools:frame.tools,maxRounds:frame.max_rounds,signal:abort.signal,
      modelCall:(body,signal)=>rpc('model',{body},signal),execute:(name,args,signal)=>rpc('tool',{name,args},signal),onEvent:event=>send({type:'event',event})});
    send({type:'result',result});
  }catch{send({type:'result',result:{ok:false,output:'',status:abort.signal.aborted?'cancelled':'failed',error:abort.signal.aborted?'CANCELLED':'NATIVE_PROTOCOL_FAILED',engine:ENGINE}});}
  finally{clearTimeout(deadline);closed=true;await runtime?.dispose();process.stdin.pause();}
}
function frame(f){
  if(++frames>MAX_FRAMES)throw new Error('TOO_MANY_FRAMES');
  if(f.type==='init'){start(f).catch(()=>{process.exitCode=1;process.stdin.destroy();});return;}
  if(f.type==='cancel'){abort.abort(new Error('CANCELLED'));return;}
  if(f.type!=='rpc_result')throw new Error('INVALID_FRAME');
  const item=pending.get(f.id);if(!item)return;pending.delete(f.id);
  if(f.ok)item.resolve(f.value);else item.reject(new Error('HOST_RPC_FAILED'));
}
process.stdin.on('data',chunk=>{try{
  if(closed)return;buffer=Buffer.concat([buffer,chunk]);
  let at;while((at=buffer.indexOf(10))>=0){if(at>LIMIT)throw new Error('FRAME_TOO_LARGE');const raw=buffer.subarray(0,at);buffer=buffer.subarray(at+1);frame(JSON.parse(raw.toString('utf8')));}
  if(buffer.length>LIMIT)throw new Error('FRAME_TOO_LARGE');
}catch{abort.abort(new Error('PROTOCOL_FAILED'));process.stdin.destroy();process.exitCode=1;}});
process.stdin.on('end',()=>abort.abort(new Error('HOST_CLOSED')));
