import {createHmac,randomBytes} from 'node:crypto';
import {BridgeError} from './errors.mjs';
import {translateRequest,completion,freeze} from './protocol.mjs';
import {connectionProfile,connectionEndpoint,connectionHeaders,connectionRequest,connectionFetch} from './connection-profile.mjs';

const FRAME_LIMIT=4*1024*1024,TOTAL_LIMIT=16*1024*1024;
const invalid=()=>{throw new BridgeError(502,'INVALID_MODEL_OUTPUT','Compatible model output is invalid.');};
const large=()=>{throw new BridgeError(502,'OUTPUT_TOO_LARGE','Compatible model output exceeded the bridge limit.');};
const incomplete=()=>{throw new BridgeError(502,'INCOMPLETE_STREAM','Compatible stream ended without its terminal contract.');};
const object=value=>value!==null&&typeof value==='object'&&!Array.isArray(value);
const kindOf=value=>({stop:'stop',tool_calls:'tool-calls',length:'max-tokens',content_filter:'content-filter'})[value];
function safe(value,secret){
  if(typeof value==='string'){if(value.includes(secret))invalid();}
  else if(value&&typeof value==='object')for(const [key,child]of Object.entries(value)){safe(key,secret);safe(child,secret);}
}
function reported(value){return typeof value==='string'&&/^[a-zA-Z0-9._:/-]{1,160}$/.test(value)?value:null;}
function usageOf(value,cacheAccounting=false){
  if(value==null)return undefined;
  const count=n=>Number.isSafeInteger(n)&&n>=0;
  if(!object(value)||![value.prompt_tokens,value.completion_tokens].every(count)
      ||(value.total_tokens!==undefined&&(!count(value.total_tokens)||value.total_tokens!==value.prompt_tokens+value.completion_tokens)))invalid();
  if(!cacheAccounting)return {inputTokens:value.prompt_tokens,outputTokens:value.completion_tokens};
  const read=value.prompt_tokens_details?.cached_tokens??value.prompt_cache_hit_tokens;
  const write=value.prompt_tokens_details?.cache_creation_tokens??value.cache_creation_input_tokens;
  if((read!==undefined&&!count(read))||(write!==undefined&&!count(write))||(read??0)+(write??0)>value.prompt_tokens)invalid();
  return {inputTokens:value.prompt_tokens-(read??0)-(write??0),outputTokens:value.completion_tokens,...read===undefined?{}:{cacheReadTokens:read},...write===undefined?{}:{cacheWriteTokens:write},totalTokens:value.prompt_tokens+value.completion_tokens};
}
export async function deliver(callback,row,signal){
  signal.throwIfAborted();let abort;
  const cancelled=new Promise((_,reject)=>{abort=()=>reject(signal.reason);signal.addEventListener('abort',abort,{once:true});});
  try{await Promise.race([Promise.resolve().then(()=>callback(structuredClone(row))),cancelled]);signal.throwIfAborted();}
  finally{signal.removeEventListener('abort',abort);}
}

// Prefix automaton keeps ambiguous secret fragments private until resolved.
function secretGuard(secret){
  const prefix=Array(secret.length).fill(0),lanes=new Map();
  for(let i=1,j=0;i<secret.length;i++){while(j&&secret[i]!==secret[j])j=prefix[j-1];if(secret[i]===secret[j])j++;prefix[i]=j;}
  return {scan(lane,text){let j=lanes.get(lane)||0;for(const char of text){while(j&&char!==secret[j])j=prefix[j-1];if(char===secret[j])j++;if(j===secret.length)invalid();}lanes.set(lane,j);},
    ambiguous(){return [...lanes.values()].some(Boolean);}};
}

export async function streamResponse(reader,signal,parserFactory,selection,contract,secret,onChunk,{cacheAccounting=false,strictToolIdentity=false,gatewayMetadata=false}={}){
  const identityInvalid=()=>{if(strictToolIdentity)throw new BridgeError(502,'INVALID_MODEL_OUTPUT','Native model output identity is invalid.','output.tool_call.identity');invalid();};
  const blocks=[],lanes=new Map(),guard=secretGuard(secret),pending=[];
  let terminal,usage,model=null,done=false,total=0,emitted=0,frameBytes=0,lineBytes=0,skipLF=false,blankCR=false;
  const decoder=new TextDecoder('utf-8',{fatal:true});let events=[];
  const parser=parserFactory({maxBufferSize:FRAME_LIMIT,onEvent:event=>events.push(event),onError:error=>{
    if(error.type==='max-buffer-size-exceeded')large();invalid();
  }});
  async function flush(){for(const row of pending)await deliver(onChunk,row,signal);pending.length=0;}
  async function emit(row){
    const bytes=Buffer.byteLength(JSON.stringify(row));if(bytes>FRAME_LIMIT||(emitted+=bytes)>TOTAL_LIMIT)large();
    pending.push(row);if(!guard.ambiguous())await flush();
  }
  async function block(type,key){
    if(!lanes.has(key)){const entry={index:blocks.length,type,text:'',id:'',name:'',arguments:'',pendingArgs:''};blocks.push(entry);lanes.set(key,entry);await emit({type:'block-start',index:entry.index,blockType:type});}
    return lanes.get(key);
  }
  async function delta(type,text){
    if(text==null)return;if(typeof text!=='string')invalid();if(!text)return;
    const entry=await block(type,type);guard.scan(type,text);entry.text+=text;
    await emit({type:`${type}-delta`,index:entry.index,text});
  }
  function wireBound(bytes){
    for(const byte of bytes){
      if(++frameBytes>FRAME_LIMIT)large();
      if(skipLF&&byte===10){skipLF=false;if(blankCR)frameBytes=0;blankCR=false;continue;}
      skipLF=false;blankCR=false;
      if(byte===10||byte===13){const blank=lineBytes===0;lineBytes=0;if(blank)frameBytes=0;skipLF=byte===13;blankCR=blank&&skipLF;}
      else lineBytes++;
    }
  }
  async function event(row){
    if(done)invalid();if(row.event!==undefined&&row.event!=='message')invalid();
    if(Buffer.byteLength(row.data)>FRAME_LIMIT)large();
    if(row.data==='[DONE]'){done=true;return;}
    let data;try{data=JSON.parse(row.data);}catch{invalid();}
    if(!object(data)||data.error||!Array.isArray(data.choices)||data.choices.length>1)invalid();safe(data,secret);
    if(data.model!=null){const next=reported(data.model);if(!next||(model!==null&&next!==model))invalid();model=next;}
    if(data.usage!=null)usage=usageOf(data.usage,cacheAccounting);
    if(!data.choices.length){if(data.usage==null)invalid();return;}
    const choice=data.choices[0];let value=choice?.delta;
    if(gatewayMetadata&&object(value)){
      value={...value};
      if(Object.hasOwn(value,'matched_stop')){
        if(value.matched_stop!==null&&(typeof value.matched_stop!=='number'||!Number.isFinite(value.matched_stop)))invalid();
        delete value.matched_stop;
      }
      for(const key of ['role','content','reasoning_content','tool_calls'])if(value[key]===null)delete value[key];
      if(Array.isArray(value.tool_calls))value.tool_calls=value.tool_calls.map(piece=>{
        if(!object(piece))return piece;
        const copy={...piece};for(const key of ['id','type'])if(copy[key]===null)delete copy[key];
        if(object(copy.function)){copy.function={...copy.function};for(const key of ['name','arguments'])if(copy.function[key]===null)delete copy.function[key];}
        return copy;
      });
    }
    if(!object(choice)||choice.index!==0||!object(value)||(value.role!==undefined&&value.role!=='assistant'))invalid();
    if(terminal&&(Object.keys(value).length||choice.finish_reason!=null))invalid();
    for(const key of Object.keys(value))if(!['role','content','reasoning_content','tool_calls'].includes(key))invalid();
    await delta('reasoning',value.reasoning_content);await delta('text',value.content);
    if(value.tool_calls!=null){
      if(!Array.isArray(value.tool_calls))invalid();
      for(const piece of value.tool_calls){
        if(!object(piece)||!Number.isSafeInteger(piece.index)||piece.index<0||piece.index>=128
            ||(piece.type!==undefined&&piece.type!=='function')||(piece.function!==undefined&&!object(piece.function)))invalid();
        const key=`call:${piece.index}`;const entry=await block('tool-call',key);
        const fn=piece.function||{};
        for(const [field,part]of [['id',piece.id],['name',fn.name]])if(part!==undefined){
          if(typeof part!=='string'||!part)identityInvalid();
          if(strictToolIdentity&&entry[field]&&part!==entry[field])identityInvalid();
          if(part!==entry[field]){guard.scan(`${key}:${field}`,part);entry[field]+=part;}
        }
        if(fn.arguments!==undefined){if(typeof fn.arguments!=='string')invalid();guard.scan(`${key}:arguments`,fn.arguments);entry.arguments+=fn.arguments;entry.pendingArgs+=fn.arguments;}
        if(entry.id){await emit({type:'tool-call-delta',index:entry.index,id:entry.id,...entry.name?{name:entry.name}:{},argumentsDelta:entry.pendingArgs});entry.pendingArgs='';}
      }
    }
    if(choice.finish_reason!=null){terminal=kindOf(choice.finish_reason);if(!terminal)invalid();}
  }
  while(!done){
    signal.throwIfAborted();const part=await reader.read();
    if(part.done){try{parser.feed(decoder.decode());}catch(error){if(error instanceof BridgeError)throw error;invalid();}for(const row of events)await event(row);events=[];if(!done)incomplete();break;}
    total+=part.value.byteLength;if(total>TOTAL_LIMIT)large();wireBound(part.value);
    try{parser.feed(decoder.decode(part.value,{stream:true}));}catch(error){if(error instanceof BridgeError)throw error;invalid();}
    for(const row of events)await event(row);events=[];
  }
  if(!terminal||frameBytes!==0)incomplete();
  const completeBlocks=blocks.map(entry=>entry.type==='tool-call'?{type:entry.type,id:entry.id,name:entry.name,arguments:entry.arguments}:{type:entry.type,text:entry.text});
  const result=completion(selection,completeBlocks,{kind:terminal},usage,contract);result.provider_reported_model=model;safe(result,secret);
  for(const entry of completeBlocks)if(entry.type==='tool-call')safe(JSON.parse(entry.arguments),secret);
  // A finish/tool end cannot authorize execution until the complete response validates.
  await reader.cancel();await flush();
  for(const [index,value]of completeBlocks.entries())await emit({type:'block-end',index,block:value});
  if(usage)await emit({type:'usage',...usage});
  await emit({type:'finish',reason:{kind:terminal}});await flush();
  return result;
}

// Ordinary API only. Official facts checked 2026-10-21; coding/gateway catalogs
// are different channels and cannot bootstrap this connection's capabilities.
// https://docs.bigmodel.cn/cn/guide/models/vlm/glm-5.3-flash
// https://docs.bigmodel.cn/cn/guide/start/concept-param
function ordinaryGlmFacts(selection,endpoint){
  if(selection?.provider!=='glm-official'||endpoint.origin!=='https://open.bigmodel.cn'
      ||endpoint.pathname.replace(/\/+$/u,'')!=='/api/paas/v4'
      ||!['glm-5.3','glm-5.3-flash','glm-5.3-flashx'].includes(selection.model))return undefined;
  // Official ordinary API docs: 1M context, 128K output, mandatory thinking.
  // Use a conservative decimal 1M admission window; preserve the native image
  // rejection until that channel has a verified image-budget implementation.
  return {verified:true,source:`dsh:glm-official/${selection.model}@2026-10-26.v2`,
    context_window:1000000,max_output_tokens:131072,input_modalities:['text'],reasoning_efforts:['low','high','max']};
}
function ordinaryGlmRequest(body,facts){
  if(!facts)return body;
  const max=body.max_tokens??body.max_completion_tokens??65536;
  if(max>facts.max_output_tokens)throw new BridgeError(400,'INVALID_REQUEST','Output limit exceeds the selected model capacity.','max_tokens');
  if(body.reasoning_effort!==undefined&&!facts.reasoning_efforts.includes(body.reasoning_effort))
    throw new BridgeError(400,'UNSUPPORTED_OPTION','Selected reasoning effort is not supported.','reasoning_effort');
  const request={...body,max_tokens:max,thinking:{type:'enabled'}};
  delete request.max_completion_tokens;
  return request;
}

export function compatibleSnapshot(selection,connection,{createParser,capability,versionKey=randomBytes(32)}={}){
  const profile=connectionProfile(connection?.transport,selection?.provider),endpoint=connectionEndpoint(connection?.api_base,profile);
  if(!['glm-official','openai-compatible'].includes(selection?.provider)||! /^[\x21-\x7e]+$/.test(connection?.api_key||''))throw new BridgeError(400,'INVALID_CONNECTION','A trusted compatible connection is required.');
  connection=Object.freeze({api_base:connection.api_base,api_key:connection.api_key,...profile?{transport:profile}:{}});
  // Caller facts are historical hints, never a provider discovery authority.
  // Recompute accurate facts before comparing the private per-process freeze.
  const facts=ordinaryGlmFacts(selection,endpoint);
  const sourceVersion='native-v1:'+createHmac('sha256',versionKey).update(JSON.stringify({selection,connection,capability:facts})).digest('hex');
  if(capability?.source_version && capability.source_version!==sourceVersion)throw new BridgeError(409,'MODEL_SNAPSHOT_CHANGED','Capability source changed.');
  const url=endpoint.href.replace(/\/+$/u,'')+'/chat/completions',frozen=freeze({...selection,...profile?.profile==='gateway-v1'?{reasoning_replay:true}:{},...facts?{model_capabilities:facts,context_window:facts.context_window,default_max_tokens:65536}: {},source_version:sourceVersion});let used=false,closed=false,controller;
  return {metadata:frozen,supplier_request_contract:'single-fetch-v1',...typeof createParser==='function'?{streaming_contract:'native-chunks-v1'}:{},close(){closed=true;controller?.abort();},async complete(body,signal,{onChunk,withdrawnToolFeedback}={}){
    if(onChunk!==undefined&&typeof onChunk!=='function')throw new TypeError('onChunk must be a trusted callback');
    if(used||closed)throw new BridgeError(503,'SNAPSHOT_CONSUMED','A model snapshot can dispatch only once.');
    used=true;signal.throwIfAborted();
    const streaming=onChunk!==undefined;
    if(streaming&&typeof createParser!=='function')throw new BridgeError(400,'UNSUPPORTED_OPTION','Compatible streaming requires the trusted SSE parser.');
    const translated=translateRequest(body,frozen,[frozen.id],{directHttp:true,withdrawnToolFeedback});
    const supplierBody=connectionRequest(ordinaryGlmRequest(body,facts),profile);
    controller=new AbortController();const callSignal=AbortSignal.any([signal,controller.signal]);let reader;
    try{
      let response;
      try{response=await connectionFetch(url,{method:'POST',redirect:'error',signal:callSignal,headers:connectionHeaders(connection.api_key,profile),body:JSON.stringify({...supplierBody,model:frozen.model,stream:streaming,...streaming?{stream_options:{include_usage:true}}:{}})},profile);}
      catch{callSignal.throwIfAborted();throw new BridgeError(502,'UPSTREAM_FAILED','Compatible model request failed.');}
      if(!response.ok){await response.body?.cancel();throw new BridgeError(response.status,`UPSTREAM_HTTP_${response.status}`,`Compatible model request failed (HTTP ${response.status}).`);}
      if(!response.body)invalid();reader=response.body.getReader();
      if(streaming){
        if(!/^text\/event-stream(?:\s*;|$)/i.test(response.headers.get('content-type')||''))invalid();
        const gateway=profile?.profile==='gateway-v1';
        return {...await streamResponse(reader,callSignal,createParser,frozen,translated.contract,connection.api_key,onChunk,{gatewayMetadata:gateway,cacheAccounting:gateway,strictToolIdentity:gateway}),
          model_snapshot:{provider:frozen.provider,model:frozen.model,native_source_version:sourceVersion}};
      }
      let text='',bytes=0;const decoder=new TextDecoder('utf-8',{fatal:true});
      for(;;){callSignal.throwIfAborted();const part=await reader.read();if(part.done)break;bytes+=part.value.byteLength;if(bytes>TOTAL_LIMIT)large();text+=decoder.decode(part.value,{stream:true});}
      text+=decoder.decode();let data;try{data=JSON.parse(text);}catch{invalid();}
      safe(data,connection.api_key);const choice=data?.choices?.[0],message=choice?.message;
      if(!message||message.role!=='assistant'||!Array.isArray(data.choices)||data.choices.length!==1)invalid();
      const blocks=[];
      if(message.content!=null){if(typeof message.content!=='string')invalid();blocks.push({type:'text',text:message.content});}
      if(message.reasoning_content!=null){if(typeof message.reasoning_content!=='string')invalid();blocks.push({type:'reasoning',text:message.reasoning_content});}
      if(message.tool_calls!=null){if(!Array.isArray(message.tool_calls))invalid();for(const call of message.tool_calls)blocks.push({type:'tool-call',id:call.id,name:call.function?.name,arguments:call.function?.arguments});}
      const usage=usageOf(data.usage,profile?.profile==='gateway-v1');
      const result=completion(frozen,blocks,{kind:kindOf(choice.finish_reason)},usage,translated.contract);
      result.model_snapshot={provider:frozen.provider,model:frozen.model,native_source_version:sourceVersion};
      result.provider_reported_model=typeof data.model==='string'&&!data.model.includes(connection.api_key)?reported(data.model):null;
      safe(result,connection.api_key);for(const block of blocks)if(block.type==='tool-call')safe(JSON.parse(block.arguments),connection.api_key);
      return result;
    }catch(error){callSignal.throwIfAborted();if(error instanceof BridgeError)throw error;throw new BridgeError(502,'UPSTREAM_FAILED','Compatible model request failed.');}
    finally{await reader?.cancel().catch(()=>{});reader?.releaseLock();}
  }};
}
