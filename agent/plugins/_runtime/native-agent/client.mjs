/** Controlled native Agent. No provider credentials, filesystem tools or presets. */
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
import {randomUUID} from 'node:crypto';
import path from 'node:path';
import {readFile} from 'node:fs/promises';

export const ENGINE='dsh-agent-loop@0.1.2-alpha.1';
export async function createRuntime(root) {
  const require=createRequire(path.join(root,'sandbox/dsh-home/profiles/headless/package.json'));
  const load=n=>import(pathToFileURL(require.resolve('@deepseek-ai/'+n)).href);
  for(const n of ['dsh-agent','dsh-agent-loop']){const filename=require.resolve('@deepseek-ai/'+n);const pkg=JSON.parse(await readFile(path.join(path.dirname(filename),'../package.json'),'utf8'));if(pkg.version!=='0.1.2-alpha.1')throw new Error('UNSUPPORTED_NATIVE_VERSION');}
  const {Context,Service}=await load('cordis');
  const ctx=new Context();
  for(const n of ['dsh-session','dsh-agent','dsh-system-prompt','dsh-tools']) {
    const m=await load(n);
    await ctx.plugin(m.default,n==='dsh-tools'?{mode:'native'}:n==='dsh-system-prompt'?{includeHarnessIdentity:false,includeRuntimeContext:false,persona:''}:{});
  }
  await load('dsh-llm');
  const active=new Map();
  class PlatformLlm extends Service {
    constructor(c){super(c,'llm')}
    async prepareCall(config){return {config,stream:o=>this.stream(o)}}
    async *stream(o){
      const run=active.get(o.sessionId);
      if(!run) throw new Error('UNKNOWN_SESSION');
      if(run.rounds>=run.maxRounds) throw new Error('MAX_ROUNDS');
      ++run.rounds;
      const body=toOpenAI(o);
      run.onEvent({type:'model_attempt',round:run.rounds});
      const envelope=await run.modelCall(body,o.signal);
      run.actualModel=envelope?.model??null;
      run.onEvent({type:'model_usage',round:run.rounds,usage:envelope?.usage??null});
      yield* completionChunks(envelope);
    }
  }
  await ctx.plugin(PlatformLlm);
  await ctx.plugin((await load('dsh-agent-loop')).default,{agents:[],maxParallelToolCalls:1});
  return {
    async run({messages,tools,modelCall,execute,maxRounds=8,signal,onEvent=()=>{}}){
      const sessionId=randomUUID();
      const state={modelCall,maxRounds,rounds:0,onEvent};active.set(sessionId,state);
      let handle, failure, failedTool=false;
      const cancel=()=>handle?.agent.cancel(new Error('CANCELLED'));
      try {
        signal?.throwIfAborted();
        handle=await ctx.agents.create({sessionId,agentOptions:{provider:'platform',model:'frozen'},setup:a=>{
          a.on('agent/error',e=>{failure=e.error;});
          a.on('tools/result',(_exec,result)=>{if(result.isError)failedTool=true;});
          a.tools.guard(exec=>!tools.some(t=>t.function.name===exec.name)?'TOOL_NOT_ALLOWED':undefined);
          for(const tool of tools){const f=tool.function;
            a.tools.register({name:f.name,description:f.description??'',parameters:f.parameters??{type:'object'},
              output:{schema:{},render:(_args,value)=>[{type:'text',text:typeof value==='string'?value:JSON.stringify(value)}]},
              execute:async(args,exec)=>{try{return await execute(f.name,args,exec.signal);}catch(e){failedTool=true;throw e;}}
            });
          }
          const system=messages.filter(m=>m.role==='system').map(m=>text(m.content)).join('\n\n');
          if(system)a.systemPrompt.section({name:'platform:instruction',order:0,text:system});
        }});
        signal?.addEventListener('abort',cancel,{once:true});
        signal?.throwIfAborted();
        // Commit prior messages to the public Session API; only newest user wakes the loop.
        const history=messages.filter(m=>m.role!=='system');
        if(!history.length||history.at(-1).role!=='user')throw new Error('LAST_MESSAGE_MUST_BE_USER');
        for(const m of history.slice(0,-1)){
          const native=nativeMessage(m);
          handle.agent.session.append(m.role==='assistant'?'assistant/message':'user/message',m.role==='assistant'?{turn:0,step:0,message:native}:{...native},{surfaceOp:'append'});
        }
        handle.agent.followup(nativeMessage(history.at(-1)));
        await handle.agent.whenIdle();
        const events=handle.agent.session.events;
        const final=events.findLast(e=>e.type==='assistant/message'&&!e.data.interrupted)?.data.message;
        const end=events.findLast(e=>e.type==='turn/end')?.data;
        const output=final?.content.filter(b=>b.type==='text').map(b=>b.text).join('')??'';
        const status=signal?.aborted?'cancelled':failure?'failed':failedTool?'tool_failed':!output?'empty':end?.reason?.kind==='max-tokens'?'incomplete':'completed';
        return {ok:status==='completed',output,status,error:failure?'NATIVE_LOOP_FAILED':status==='completed'?null:status.toUpperCase(),engine:ENGINE,rounds:state.rounds,actual_model:state.actualModel??null,session_id:sessionId};
      }finally{
        signal?.removeEventListener('abort',cancel);
        if(handle){handle.agent.cancel(new Error('CLEANUP'));await handle.agent.whenIdle();await handle.dispose();}
        active.delete(sessionId);
      }
    },
    async dispose(){await ctx.fiber.dispose();},
    ctx,
  };
}
function text(content){if(typeof content==='string')return content;if(Array.isArray(content)&&content.every(b=>b.type==='text'&&typeof b.text==='string'))return content.map(b=>b.text).join('');throw new Error('UNSUPPORTED_CONTENT');}
function nativeMessage(m){
  const content=m.content==null?[]:[{type:'text',text:text(m.content)}];
  if(m.reasoning_content)content.unshift({type:'reasoning',text:m.reasoning_content});
  for(const c of m.tool_calls??[])content.push({type:'tool-call',id:c.id,name:c.function.name,arguments:c.function.arguments});
  if(m.role==='tool')return {id:randomUUID(),role:'user',source:{kind:'tool',callId:m.tool_call_id},content:[{type:'tool-result',toolCallId:m.tool_call_id,content,isError:false}]};
  return {id:randomUUID(),role:m.role,source:m.role==='user'?{kind:'user'}:{kind:'plugin',plugin:'platform-native-agent'},content};
}
export function toOpenAI(o){
  const toolResult=(id,content)=>{
    if(typeof id!=='string'||!id.trim())throw new Error('INVALID_TOOL_CALL_ID');
    if(!Array.isArray(content)||content.some(b=>b.type!=='text'||typeof b.text!=='string'))throw new Error('UNSUPPORTED_TOOL_CONTENT');
    return {role:'tool',tool_call_id:id,content:content.map(b=>b.text).join('')};
  };
  const messages=[];
  if(o.system)messages.push({role:'system',content:o.system});
  for(const m of o.messages){
    if(m.role==='tool'){
      const id=m.source?.kind==='tool'?m.source.callId:undefined;
      if(m.toolCallId!==undefined&&m.toolCallId!==id)throw new Error('INVALID_TOOL_CALL_ID');
      messages.push(toolResult(id,m.content));
      continue;
    }
    const normal=m.content.filter(b=>['text','reasoning','tool-call','image'].includes(b.type));
    if(normal.length){const row={role:m.role,content:normal.filter(b=>b.type==='text').map(b=>b.text).join('')};
      if(normal.some(b=>b.type==='image')){if(m.role!=='user')throw Error('UNSUPPORTED_CONTENT');row.content=normal.map(b=>{if(b.type==='text')return {type:'text',text:b.text};if(b.type!=='image'||typeof b.data!=='string'||!['image/png','image/jpeg','image/gif','image/webp'].includes(b.mimeType))throw Error('UNSUPPORTED_CONTENT');return {type:'image_url',image_url:{url:`data:${b.mimeType};base64,${b.data}`}};});}
      const reasoning=normal.filter(b=>b.type==='reasoning').map(b=>b.text).join('');if(reasoning)row.reasoning_content=reasoning;
      const calls=normal.filter(b=>b.type==='tool-call').map(b=>({id:b.id,type:'function',function:{name:b.name,arguments:b.arguments}}));if(calls.length)row.tool_calls=calls;
      messages.push(row);
    }
    for(const b of m.content.filter(b=>b.type==='tool-result'))messages.push(toolResult(b.toolCallId,b.content));
    if(m.content.some(b=>!['text','reasoning','tool-call','tool-result','image'].includes(b.type)))throw new Error('UNSUPPORTED_CONTENT');
  }
  return {messages,...o.tools?.length?{tools:o.tools.map(f=>({type:'function',function:f}))}:{},
    ...(o.reasoningEffort!==undefined?{reasoning_effort:o.reasoningEffort}:{}),
    ...(Number.isSafeInteger(o.maxTokens)&&o.maxTokens>0?{max_tokens:o.maxTokens}:{})};
}
export function* completionChunks(e){
  const choice=e?.choices?.[0], m=choice?.message;
  if(!m||!['stop','tool_calls','length'].includes(choice.finish_reason))throw new Error('INVALID_COMPLETION');
  let index=0;
  if(m.reasoning_content){yield {type:'reasoning-delta',index:index++,text:m.reasoning_content};}
  if(m.content!=null){if(typeof m.content!=='string')throw new Error('UNSUPPORTED_CONTENT');yield {type:'text-delta',index:index++,text:m.content};}
  for(const c of m.tool_calls??[]){if(c.type!=='function'||typeof c.id!=='string'||typeof c.function?.name!=='string'||typeof c.function?.arguments!=='string')throw new Error('INVALID_TOOL_CALL');yield {type:'tool-call-delta',index:index++,id:c.id,name:c.function.name,argumentsDelta:c.function.arguments};}
  if(e.usage){const u=e.usage;if(!Number.isSafeInteger(u.prompt_tokens)||u.prompt_tokens<0||!Number.isSafeInteger(u.completion_tokens)||u.completion_tokens<0)throw new Error('INVALID_USAGE');const cache=u.prompt_tokens_details?.cached_tokens??u.prompt_cache_hit_tokens; if(cache!=null&&(!Number.isSafeInteger(cache)||cache<0||cache>u.prompt_tokens))throw new Error('INVALID_USAGE'); yield {type:'usage',usage:{inputTokens:u.prompt_tokens-(cache??0),outputTokens:u.completion_tokens,...cache==null?{}:{cacheReadTokens:cache},...u.completion_tokens_details?.reasoning_tokens==null?{}:{reasoningTokens:u.completion_tokens_details.reasoning_tokens}}};}
  yield {type:'finish',reason:{kind:choice.finish_reason==='length'?'max-tokens':'completed'}};
}
