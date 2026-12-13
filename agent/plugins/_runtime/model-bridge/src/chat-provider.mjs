import {BridgeError,upstreamError} from './errors.mjs';
import {streamResponse} from './compatible.mjs';
/** Official DSH LlmAdapter extension: one fetch, one authoritative Chat parser. */
export function createChatProvider({llm,createParser,selection,effective,credential,userId}){
 let request,contract,failure;
 const controller=new AbortController();
 class ChatProvider extends llm.LlmAdapter{
  providerInfo(provider){return {id:provider,name:'DeepSeek Chat Completions'};}
  providerRetryPolicy(){return {mode:'normal',maxRetries:0};}
  async resolveModel(provider,model){const catalog=effective.models?.find(row=>row.id===model);return {provider,id:model,name:catalog?.name??model,context:{contextWindow:catalog?.contextWindow??effective.defaultContextWindow},defaultMaxTokens:catalog?.maxTokens??effective.maxTokens,inputModalities:catalog?.inputModalities??['text'],systemPromptUpdate:'in-history',reasoning:{efforts:['off','low','high','max'].map(id=>({id,name:id})),defaultEffort:effective.reasoningEffort??(effective.thinking==='disabled'?'off':'high')}};}
  async *stream(options){
   if(!request)throw upstreamError('INVALID_REQUEST');
   const signal=AbortSignal.any([options.signal,controller.signal].filter(Boolean));
   signal.throwIfAborted();
   const channel=new TransformStream(),writer=channel.writable.getWriter(),reader=channel.readable.getReader();
   const payload={...request,model:selection.model,stream:true,stream_options:{include_usage:true},max_tokens:options.maxTokens??effective.maxTokens};
   delete payload.max_completion_tokens;
   if(options.temperature!==undefined)payload.temperature=options.temperature;
   payload.thinking={type:(options.reasoningEffort!==undefined?options.reasoningEffort==='off':effective.thinking==='disabled')?'disabled':'enabled'};
   if(payload.thinking.type==='enabled')payload.reasoning_effort=options.reasoningEffort??effective.reasoningEffort??'high';else delete payload.reasoning_effort;
   let rawReader,terminalDelivered=false,idleTimer;
   const activity=()=>{clearTimeout(idleTimer);idleTimer=setTimeout(()=>{failure=upstreamError('TIMEOUT');controller.abort();},effective.streamIdleTimeoutMs);idleTimer.unref();};
   const headers={...llm.attributionHeaders(),'content-type':'application/json',authorization:`Bearer ${credential.value}`,'x-deepseek-harness-user-id':userId,...options.sessionId?{'x-deepseek-harness-session-id':String(options.sessionId)}:{}};
   const work=(async()=>{
    try{
     activity();
     let response;
     try{
        response=await fetch(effective.baseURL.replace(/\/+$/u,'')+'/chat/completions',{method:'POST',headers,body:JSON.stringify(payload),redirect:'error',signal});
     }catch(error){throw error instanceof BridgeError?error:upstreamError(signal.aborted?'ABORTED':'TRANSPORT');}
        if(!response.ok){await response.body?.cancel();throw upstreamError(response.status===401||response.status===403?'AUTH':response.status===429?'RATE_LIMIT':'SERVER');}
        if(!response.body||!/^text\/event-stream(?:\s*;|$)/i.test(response.headers.get('content-type')??''))throw upstreamError('MALFORMED_RESPONSE');
        let bytes=0;const bounded=response.body.pipeThrough(new TransformStream({transform(chunk,sink){activity();bytes+=chunk.byteLength;if(bytes>16*1024*1024)throw new BridgeError(502,'OUTPUT_TOO_LARGE','Model output exceeded the bridge limit.');sink.enqueue(chunk);}}));
        rawReader=bounded.getReader();
        await streamResponse(rawReader,signal,createParser,selection,contract,credential.value,async row=>{if(row.type==='finish')terminalDelivered=true;const native=row.type==='usage'?{type:'usage',usage:Object.fromEntries(Object.entries(row).filter(([key])=>key!=='type'))}:row;await writer.write(native);},{cacheAccounting:true,strictToolIdentity:true});
     await writer.close();
    }catch(error){failure??=error instanceof BridgeError?error:upstreamError(signal.aborted?'ABORTED':'MALFORMED_RESPONSE');controller.abort();await writer.abort(failure).catch(()=>{});}finally{clearTimeout(idleTimer);}
   })();
   try{for(;;){signal.throwIfAborted();const row=await reader.read();if(row.done)break;yield row.value;}await work;}
   finally{if(!terminalDelivered)controller.abort();else await work;await reader.cancel().catch(()=>{});reader.releaseLock();await rawReader?.cancel().catch(()=>{});rawReader?.releaseLock();await work;}
  }
 }
 const adapter=new ChatProvider();
 return {adapter,bind(body,translated){request=structuredClone(body);request.messages=request.messages.map(message=>({...message,content:Array.isArray(message.content)?(message.content.some(block=>block.type==='image_url')?message.content:message.content.map(block=>block.text).join('')):message.content??''}));if(translated.contract.json)request.messages.unshift({role:'system',content:translated.options.messages[0].content.map(block=>block.text).join('')});contract=translated.contract;},get failure(){return failure;},close(){controller.abort();}};
}
