import { randomUUID } from 'node:crypto';
import { BridgeError, upstreamError } from './errors.mjs';

const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const bad = (param, message = 'Invalid request value.', code = 'INVALID_REQUEST') => { throw new BridgeError(400, code, message, param); };
const unsupported = param => bad(param, 'This semantic option is not supported by the native main-model route.', 'UNSUPPORTED_OPTION');
function keys(value, allowed, param) {
  if (!object(value)) bad(param);
  for (const key of Object.keys(value)) if (!allowed.includes(key)) unsupported(`${param}.${key}`);
}
function nonempty(value, param) { if (typeof value !== 'string' || !value.trim()) bad(param); return value; }
export function freeze(value) {
  if (value && typeof value === 'object') { for (const x of Object.values(value)) freeze(x); Object.freeze(value); }
  return value;
}
/** Trusted host contract. Capability facts and tenant limits are distinct objects. */
export function modelCapabilities(value) {
  if (value === undefined) return undefined;
  const allowed=['context_window','max_output_tokens','adapter_default_output_guard','input_modalities','reasoning_efforts','source','source_version','verified'];
  if (!object(value) || Object.keys(value).some(k=>!allowed.includes(k)) || value.verified!==true
      || typeof value.source!=='string' || !value.source || value.source.length>200) bad('model_capabilities');
  if(value.source_version!==undefined && (typeof value.source_version!=='string'||value.source_version.length>200))bad('model_capabilities');
  for(const key of ['context_window','max_output_tokens','adapter_default_output_guard']) if(value[key]!==undefined && (!Number.isSafeInteger(value[key]) || value[key]<=0)) bad('model_capabilities');
  for(const [key,values] of [['input_modalities',['text','image']],['reasoning_efforts',['off','none','minimal','low','medium','high','xhigh','max']]]) {
    if(value[key]!==undefined && (!Array.isArray(value[key]) || new Set(value[key]).size!==value[key].length || value[key].some(v=>!values.includes(v)))) bad('model_capabilities');
  }
  return freeze(structuredClone(value));
}
export function executionLimits(value, facts) {
  if(value===undefined)return undefined;
  const allowed=['context_budget','max_output','allow_text','allow_images','reasoning_effort','policy_revision','policy_hash'];
  if(!object(value) || Object.keys(value).some(k=>!allowed.includes(k))
      || typeof value.allow_text!=='boolean' || typeof value.allow_images!=='boolean'
      || !Number.isSafeInteger(value.policy_revision) || value.policy_revision<0
      || typeof value.policy_hash!=='string' || !/^[a-f0-9]{64}$/.test(value.policy_hash)) bad('execution_limits');
  for(const key of ['context_budget','max_output']) if(value[key]!==undefined && (!Number.isSafeInteger(value[key]) || value[key]<=0)) bad('execution_limits');
  if(value.reasoning_effort!==undefined && !['off','none','minimal','low','medium','high','xhigh','max'].includes(value.reasoning_effort)) bad('execution_limits');
  if(value.context_budget!==undefined && value.max_output!==undefined && value.max_output>=value.context_budget) bad('execution_limits');
  if(facts!==undefined){
    const capability=modelCapabilities(facts.model_capabilities);
    const window=capability?.context_window??facts.context_window;
    const unavailable=()=>{throw new BridgeError(409,'MODEL_CAPABILITY_UNAVAILABLE','Selected model capability is not verified.');};
    if(value.context_budget!==undefined){if(!window)unavailable();if(value.context_budget>window)bad('execution_limits.context_budget');}
    if(value.max_output!==undefined){const guard=capability?.max_output_tokens??capability?.adapter_default_output_guard;if(!guard)unavailable();if(value.max_output>guard)bad('execution_limits.max_output');}
    if(value.allow_images && !capability?.input_modalities?.includes('image'))unavailable();
    if(value.reasoning_effort!==undefined && !capability?.reasoning_efforts?.includes(value.reasoning_effort))unavailable();
  }
  return freeze(structuredClone(value));
}
export function applyExecutionLimits(body, value, facts) {
  const limits=executionLimits(value,facts);if(!limits)return body;
  const image=body.messages?.some(m=>Array.isArray(m.content)&&m.content.some(b=>['image_url','image'].includes(b?.type)));
  if(image ? !limits.allow_images : !limits.allow_text) throw new BridgeError(403,'MODEL_INPUT_DISABLED','Selected input mode is disabled.');
  const request=structuredClone(body),specified=body.max_tokens??body.max_completion_tokens;
  if(specified!==undefined && (!Number.isSafeInteger(specified)||specified<1))bad('max_tokens');
  const ceiling=limits.max_output;
  if(ceiling!==undefined && specified!==undefined && specified>ceiling)bad('max_tokens');
  if(ceiling!==undefined){delete request.max_completion_tokens;request.max_tokens=specified??ceiling;}
  if(limits.reasoning_effort!==undefined){
    if(body.reasoning_effort!==undefined && body.reasoning_effort!==limits.reasoning_effort)bad('reasoning_effort');
    request.reasoning_effort=limits.reasoning_effort;
  }
  if(limits.context_budget!==undefined && request.max_tokens!==undefined && request.max_tokens>=limits.context_budget)bad('max_tokens');
  return request;
}
/** Public native fixed-density estimator; never report it as supplier token usage. */
export function estimateRequestBudget(body, metadata, meter) {
  if(!meter?.estimateMessage || !meter?.estimateToolsTokens)throw new BridgeError(409,'MODEL_BUDGET_UNAVAILABLE','Native request estimation is unavailable.');
  // Pure estimator cannot price route-specific visual tokens from inline uploads.
  if(body.messages?.some(m=>Array.isArray(m.content)&&m.content.some(b=>b?.type==='image_url')))
    throw new BridgeError(409,'MODEL_BUDGET_UNAVAILABLE','Image request estimation requires native route pricing.');
  const {options}=translateRequest(body,metadata,[body.model],{directHttp:true});
  const input=options.messages.reduce((n,m)=>n+meter.estimateMessage(m),0)
    +meter.estimateToolsTokens({tools:options.tools})
    +(options.system?meter.estimateMessage({role:'system',content:[{type:'text',text:options.system}]}):0);
  const output=options.maxTokens??metadata.default_max_tokens;
  if(!Number.isSafeInteger(output)||output<=0)throw new BridgeError(409,'MODEL_BUDGET_UNAVAILABLE','An output reservation is required for budget admission.');
  return freeze({basis:'dsh-fixed-density-heuristic',input_tokens:input,output_reserve:output,total_tokens:input+output});
}
/** Versioned, trusted internal LlmAdapter vocabulary. No bearer or disk paths. */
export function translateNativeRequest(body, selection, aliases=[]) {
 keys(body,['format','model','messages','tools','toolHistory','system','temperature','max_tokens','stop','reasoning_effort','images','sessionId','purpose'],'request');
 if(body.format!=='dsh-native-v1')bad('format');
 if(body.model!=null&&!['main','default','product-main',selection.model,...aliases].includes(body.model))bad('model','Model override rejected.','MODEL_OVERRIDE');
 if(!Array.isArray(body.messages)||!body.messages.length||body.messages.length>4096)bad('messages');
 const id=(v,p)=>{if(typeof v!=='string'||!v||v.length>160)bad(p);};
 const json=(v,p)=>{let text;try{text=JSON.stringify(v);}catch{bad(p);}if(text===undefined||Buffer.byteLength(text)>262144)bad(p);};
 const pending=new Set(),seen=new Set(),messageIds=new Set(),imageRefs=new Map();let imageCount=0,occurrenceBytes=0;
 const messages=body.messages.map((m,i)=>{
  const p='messages.'+i;keys(m,['id','role','source','content','toolCallId','isError'],p);
  if(!['system','developer','user','assistant','tool'].includes(m.role)||!Array.isArray(m.content)||m.content.length>4096)bad(p);
  if(m.id!==undefined){id(m.id,p);if(messageIds.has(m.id))bad(p);messageIds.add(m.id);}
  if(m.source!==undefined){if(!object(m.source))bad(p);id(m.source.kind,p);json(m.source,p);}
  if(m.role!=='tool'&&pending.size)bad(p,'Every tool call needs its result.');
  if(m.role==='assistant'){
   if(m.source?.kind!=='model')bad(p);id(m.source.provider,p);id(m.source.model,p);
   const replay=m.source.replayState;
   if(replay!==undefined){keys(replay,['response','blocks'],p);if(!Object.hasOwn(replay,'response'))bad(p);
    if(replay.blocks!==undefined&&(!Array.isArray(replay.blocks)||replay.blocks.length!==m.content.length))bad(p);json(replay,p);}
  }
  if(m.role==='tool'){
   if(!pending.delete(m.toolCallId)||m.source?.kind!=='tool'||m.source.callId!==m.toolCallId||(m.isError!==undefined&&typeof m.isError!=='boolean'))bad(p);
  }else if(m.toolCallId!==undefined||m.isError!==undefined)bad(p);
  for(const b of m.content){
   if(b?.type==='text'||b?.type==='reasoning'){keys(b,['type','text'],p);if(typeof b.text!=='string'||(b.type==='reasoning'&&m.role!=='assistant'))bad(p);}
   else if(b?.type==='tool-call'&&m.role==='assistant'){keys(b,['type','id','name','arguments'],p);id(b.id,p);
    if(seen.has(b.id)||typeof b.name!=='string'||!/^[-\w]{1,64}$/.test(b.name)||typeof b.arguments!=='string')bad(p);
    jsonObject(b.arguments,p);seen.add(b.id);pending.add(b.id);}
   else if(b?.type==='image'&&['user','tool'].includes(m.role)){
    keys(b,['type','attachment','offloaded'],p);if(b.offloaded!==undefined&&b.offloaded!==true)bad(p);
    keys(b.attachment,['attachmentId','mediaType','bytes','width','height','name','originalDimensions'],p);
    const r=b.attachment;if(!/^sha256:[a-f0-9]{64}$/.test(r.attachmentId)||!['image/png','image/jpeg','image/gif','image/webp'].includes(r.mediaType)
      ||!['bytes','width','height'].every(k=>Number.isSafeInteger(r[k])&&r[k]>0)||r.bytes>MAX_IMAGE_BYTES||r.width>8192||r.height>8192||r.width*r.height>64000000)bad(p);
    imageCount++;occurrenceBytes+=r.bytes;if(imageCount>8||occurrenceBytes>MAX_IMAGE_BYTES)bad(p);
    if(r.name!==undefined&&(typeof r.name!=='string'||r.name.length>255||/[\/\\\0]/.test(r.name)))bad(p);
    if(r.originalDimensions!==undefined){keys(r.originalDimensions,['width','height'],p);if(!['width','height'].every(k=>Number.isSafeInteger(r.originalDimensions[k])&&r.originalDimensions[k]>0))bad(p);}
    const previous=imageRefs.get(r.attachmentId);if(previous&&JSON.stringify(previous)!==JSON.stringify(r))bad(p);imageRefs.set(r.attachmentId,r);
   }else if(['tool-addition','tool-removal'].includes(b?.type)&&m.role==='developer'){
    keys(b,['type','toolName'],p);if(!/^[-\w]{1,64}$/.test(b.toolName))bad(p);
   }else bad(p,'Unsupported native content.','UNSUPPORTED_OPTION');
  }
  return structuredClone(m);
 });
 if(pending.size)bad('messages');
 const schemas=(list,p)=>{if(!Array.isArray(list)||list.length>128)bad(p);const names=new Set();for(const t of list){
  keys(t,['name','description','parameters','deferLoading'],p);if(!/^[-\w]{1,64}$/.test(t.name)||names.has(t.name)||typeof t.description!=='string'||!object(t.parameters)||(t.deferLoading!==undefined&&typeof t.deferLoading!=='boolean'))bad(p);names.add(t.name);json(t,p);}return structuredClone(list);};
 const options={provider:selection.provider,model:selection.model,messages};
 if(body.tools!==undefined)options.tools=schemas(body.tools,'tools');
 if(body.toolHistory!==undefined){keys(body.toolHistory,['tools','updates'],'toolHistory');schemas(body.toolHistory.tools,'toolHistory');
  if(!Array.isArray(body.toolHistory.updates)||body.toolHistory.updates.length>4096)bad('toolHistory');
  for(const u of body.toolHistory.updates){keys(u,['messageId','additions'],'toolHistory');id(u.messageId,'toolHistory');schemas(u.additions,'toolHistory');}options.toolHistory=structuredClone(body.toolHistory);}
 if(body.system!==undefined){if(typeof body.system!=='string')bad('system');options.system=body.system;}
 if(body.temperature!==undefined){if(typeof body.temperature!=='number'||!Number.isFinite(body.temperature)||body.temperature<0||body.temperature>2)bad('temperature');options.temperature=body.temperature;}
 if(body.max_tokens!==undefined){if(!Number.isSafeInteger(body.max_tokens)||body.max_tokens<1)bad('max_tokens');options.maxTokens=body.max_tokens;}
 if(body.reasoning_effort!==undefined){id(body.reasoning_effort,'reasoning_effort');options.reasoningEffort=body.reasoning_effort;}
 if(body.stop!==undefined){if(!Array.isArray(body.stop)||body.stop.length<1||body.stop.length>16||body.stop.some(x=>typeof x!=='string'||!x))bad('stop');options.stop=[...body.stop];}
 if(body.sessionId!==undefined){id(body.sessionId,'sessionId');options.sessionId=body.sessionId;}
 if(body.purpose!==undefined){if(!['compaction','session-title'].includes(body.purpose))bad('purpose');options.purpose=body.purpose;}
 const images=body.images??[];if(!Array.isArray(images)||images.length>8||images.length!==imageRefs.size)bad('images');
 let imageBytes=0;const uploads=new Map();
 for(const entry of images){keys(entry,['attachmentId','mediaType','data'],'images');const ref=imageRefs.get(entry.attachmentId);
  if(!ref||uploads.has(entry.attachmentId)||entry.mediaType!==ref.mediaType||typeof entry.data!=='string'||entry.data.length>Math.ceil(MAX_IMAGE_BYTES/3)*4||!/^([A-Za-z0-9+/]{4})*([A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/.test(entry.data))bad('images');
  const bytes=Buffer.from(entry.data,'base64');imageBytes+=bytes.length;if(!bytes.length||bytes.length!==ref.bytes||imageBytes>MAX_IMAGE_BYTES||bytes.toString('base64')!==entry.data)bad('images');uploads.set(entry.attachmentId,{ref,data:bytes});
 }
 return {options,uploads,contract:{native:true},extensions:{}};
}
// Local contract stays below the existing 4 MiB HTTP envelope limit.
const MAX_IMAGE_BYTES = 2 * 1024 * 1024;
function inlineImage(part, param, vision) {
  if (!vision) unsupported(param);
  keys(part, ['type', 'image_url'], param);
  keys(part.image_url, ['url', 'detail'], `${param}.image_url`);
  const {url, detail} = part.image_url;
  if (detail !== undefined && !['auto','low','high','original'].includes(detail)) bad(param);
  if (typeof url !== 'string' || url.length > Math.ceil(MAX_IMAGE_BYTES / 3) * 4 + 32) bad(param);
  const match = /^data:image\/(png|jpeg|gif|webp);base64,([A-Za-z0-9+/]+={0,2})$/.exec(url);
  if (!match || match[2].length % 4) bad(param);
  const bytes = Buffer.from(match[2], 'base64');
  if (!bytes.length || bytes.length > MAX_IMAGE_BYTES || bytes.toString('base64') !== match[2]) bad(param);
  const magic = {png: bytes.subarray(0,8).equals(Buffer.from('89504e470d0a1a0a','hex')),
    jpeg: bytes[0]===255 && bytes[1]===216 && bytes[2]===255,
    gif: ['GIF87a','GIF89a'].includes(bytes.subarray(0,6).toString('ascii')),
    webp: bytes.subarray(0,4).toString('ascii')==='RIFF' && bytes.subarray(8,12).toString('ascii')==='WEBP'};
  if (!magic[match[1]]) bad(param);
  vision.count++; vision.bytes += bytes.length;
  if (vision.count > 8 || vision.bytes > MAX_IMAGE_BYTES) bad(param);
  return {type:'image_url',image_url:{url,...detail === undefined ? {} : {detail}}};
}
function textContent(value, param, nullable = false, vision = null) {
  if (value == null && nullable) return [];
  if (typeof value === 'string') return [{ type: 'text', text: value }];
  if (!Array.isArray(value) || value.length === 0) bad(param);
  return value.map((part, i) => {
    if (part?.type === 'image_url') return inlineImage(part, `${param}.${i}`, vision);
    keys(part, ['type', 'text'], `${param}.${i}`);
    if (part.type !== 'text') unsupported(param);
    if (typeof part.text !== 'string') bad(param);
    return { type: 'text', text: part.text };
  });
}
const textOf = blocks => blocks.filter(b => b.type === 'text').map(b => b.text).join('');
function jsonObject(text, param) {
  let value; try { value = JSON.parse(text); } catch { bad(param, 'Expected JSON object text.'); }
  if (!object(value)) bad(param, 'Expected JSON object text.');
  return value;
}

export function translateRequest(body, selection, aliases = [], {directHttp = false, withdrawnToolFeedback = []} = {}) {
  keys(body, ['model', 'messages', 'tools', 'tool_choice', 'response_format', 'temperature', 'max_tokens', 'max_completion_tokens', 'stop', 'n', 'stream', 'reasoning_effort'], 'request');
  // Native adapters need a leading-system projection; compatible HTTP forwards
  // the validated original OpenAI messages/options, including late host hints.
  const direct = selection.provider === 'deepseek-official' || directHttp === true;
  // 允许的模型名：主模型别名、本次解析出的精确模型，以及平台目录里本次请求显式选择的 id。
  if (body.model != null && !['main', 'default', 'product-main', selection.model, ...aliases].includes(body.model)) bad('model', 'Model must be the product main-model alias, its current exact model, or a catalog model selected for this call.', 'MODEL_OVERRIDE');
  if (body.n != null && body.n !== 1) unsupported('n');
  if (body.stream != null && body.stream !== false) unsupported('stream');
  if (!Array.isArray(body.messages) || !body.messages.length || body.messages.length > 4096) bad('messages');
  const pending = new Set(), seen = new Set(), historicalTools = new Set();
  let conversationStarted = false;
  const systems = [];
  const messages = [];
  const vision = {count:0, bytes:0};
  for (const [i, m] of body.messages.entries()) {
    const p = `messages.${i}`;
    keys(m, ['role', 'content', 'tool_calls', 'tool_call_id', 'reasoning_content'], p);
    if (!['system', 'user', 'assistant', 'tool'].includes(m.role)) unsupported(`${p}.role`);
    if (m.role !== 'assistant' && (m.tool_calls != null || m.reasoning_content != null)) bad(p);
    if (m.role !== 'tool' && m.tool_call_id != null) bad(p);
    if (m.role !== 'tool' && pending.size) bad(p, 'Every preceding tool call must have a matching result.');
    const content = textContent(m.content, `${p}.content`, m.role === 'assistant' && Array.isArray(m.tool_calls) && m.tool_calls.length > 0, m.role === 'user' && (selection.provider === 'deepseek-official' || selection.model_capabilities?.input_modalities?.includes('image')) ? vision : null);
    if (m.role === 'system' && !direct) {
      if (conversationStarted) unsupported(`${p}.role`);
      systems.push(textOf(content)); continue;
    }
    if (m.role !== 'system') conversationStarted = true;
    let source = { kind: 'plugin', plugin: 'plugin-model-bridge' };
    if (m.role === 'assistant') {
      if (m.reasoning_content != null) {
        if (!direct) unsupported(`${p}.reasoning_content`);
        if (typeof m.reasoning_content !== 'string') bad(`${p}.reasoning_content`);
        content.unshift({ type: 'reasoning', text: m.reasoning_content });
      }
      if (m.tool_calls != null) {
        if (!Array.isArray(m.tool_calls) || !m.tool_calls.length) bad(`${p}.tool_calls`);
        for (const tc of m.tool_calls) {
          keys(tc, ['id', 'type', 'function'], `${p}.tool_calls`);
          if (tc.type !== 'function') unsupported(`${p}.tool_calls.type`);
          keys(tc.function, ['name', 'arguments'], `${p}.tool_calls.function`);
          const id = nonempty(tc.id, p), name = nonempty(tc.function.name, p);
          if (seen.has(id)) bad(p, 'Duplicate tool call id.');
          if (typeof tc.function.arguments !== 'string') bad(p);
          jsonObject(tc.function.arguments, p);
          seen.add(id); pending.add(id); historicalTools.add(name);
          content.push({ type: 'tool-call', id, name, arguments: tc.function.arguments });
        }
      }
    }
    if (m.role === 'tool') {
      if (!pending.delete(m.tool_call_id)) bad(p, 'Tool result has no pending call.');
      if (!textOf(content)) unsupported(`${p}.content`); // native adapters replace empty results with '(no output)'
      source = { kind: 'tool', callId: m.tool_call_id };
      messages.push({ id: randomUUID(), role: 'user', source, content: [{ type: 'tool-result', toolCallId: m.tool_call_id, content, isError: false }] });
    } else messages.push({ id: randomUUID(), role: m.role, content, source });
  }
  if (pending.size) bad('messages', 'Tool calls require results before the next model call.');
  if (!messages.length) bad('messages');
  let tools;
  const names = new Set();
  if (body.tools != null) {
    if (!Array.isArray(body.tools) || body.tools.length > 128) bad('tools');
    tools = body.tools.map(tool => {
      keys(tool, ['type', 'function'], 'tools');
      if (tool.type !== 'function') unsupported('tools.type');
      keys(tool.function, ['name', 'description', 'parameters', 'strict'], 'tools.function');
      const fn = tool.function;
      if (fn.strict != null && fn.strict !== false) unsupported('tools.function.strict');
      const name = nonempty(fn.name, 'tools.function.name');
      if (!/^[A-Za-z0-9_-]{1,64}$/.test(name) || names.has(name)) bad('tools.function.name');
      names.add(name);
      if (fn.description != null && typeof fn.description !== 'string') bad('tools.function.description');
      if (fn.parameters != null && !object(fn.parameters)) bad('tools.function.parameters');
      return { name, description: fn.description ?? '', parameters: structuredClone(fn.parameters ?? { type: 'object', properties: {} }) };
    });
  }
  const extensions = {};
  const choice = body.tool_choice ?? 'auto';
  let requiredName;
  if (object(choice)) {
    keys(choice, ['type', 'function'], 'tool_choice');
    keys(choice.function, ['name'], 'tool_choice.function');
    if (choice.type !== 'function' || !names.has(choice.function.name)) bad('tool_choice');
    requiredName = choice.function.name;
  } else if (!['none', 'auto', 'required'].includes(choice)) bad('tool_choice');
  if ((choice === 'required' || requiredName) && !names.size) bad('tool_choice');
  if (!direct && (choice === 'required' || requiredName)) unsupported('tool_choice');
  if (direct && choice !== 'auto') extensions.tool_choice = structuredClone(choice);
  // Removing tools is an exact representation of 'none' for pi; history remains intact.
  if (!direct && choice === 'none') tools = undefined;
  let json = false;
  if (body.response_format != null) {
    keys(body.response_format, ['type', 'json_schema'], 'response_format');
    const format = body.response_format;
    if (format.type === 'json_schema') unsupported('response_format.json_schema');
    if (!['text', 'json_object'].includes(format.type)) unsupported('response_format.type');
    if (format.json_schema != null) bad('response_format.json_schema');
    if (format.type === 'json_object') {
      if (!direct) unsupported('response_format');
      json = true;
      extensions.response_format = { type: 'json_object' };
      // Required by the provider JSON-mode contract, with no fabricated schema enforcement.
      messages.unshift({ id: randomUUID(), role: 'system', source: { kind: 'plugin', plugin: 'plugin-model-bridge' }, content: [{ type: 'text', text: 'Return a valid JSON object when producing an answer. Do not wrap JSON in Markdown.' }] });
    }
  }
  const options = { ...selection, messages, ...(systems.length ? { system: systems.join('\n\n') } : {}), ...(tools?.length ? { tools } : {}) };
  if (body.temperature != null) {
    if (typeof body.temperature !== 'number' || !Number.isFinite(body.temperature) || body.temperature < 0 || body.temperature > 2) bad('temperature');
    options.temperature = body.temperature;
  }
  if (body.max_tokens != null && body.max_completion_tokens != null) bad('max_completion_tokens', 'Specify only one output token limit.');
  if (body.max_completion_tokens != null && !direct) unsupported('max_completion_tokens');
  const maxTokens = body.max_tokens ?? body.max_completion_tokens;
  if (maxTokens != null) {
    if (!Number.isSafeInteger(maxTokens) || maxTokens < 1) bad('max_tokens');
    options.maxTokens = maxTokens;
  }
  if (body.reasoning_effort != null) {
    nonempty(body.reasoning_effort, 'reasoning_effort');
    options.reasoningEffort = body.reasoning_effort;
  }
  if (body.stop != null) {
    if (!direct) unsupported('stop');
    const stop = typeof body.stop === 'string' ? [body.stop] : body.stop;
    if (!Array.isArray(stop) || stop.length < 1 || stop.length > 16 || stop.some(x => typeof x !== 'string' || !x)) bad('stop');
    options.stop = [...stop];
  }
  const rejectable = new Set(['read_project_doc','find_business_tools','find_files','use_resource','use_capability']);
  if (!Array.isArray(withdrawnToolFeedback) || withdrawnToolFeedback.length > rejectable.size
    || new Set(withdrawnToolFeedback).size !== withdrawnToolFeedback.length
    || withdrawnToolFeedback.some(name => !rejectable.has(name) || !historicalTools.has(name) || names.has(name)))
    bad('withdrawn_tool_feedback', 'Invalid trusted historical refusal marker.', 'INVALID_ROUTE');
  return { options: freeze(options), extensions: freeze(extensions), contract: freeze({ json, choice, requiredName, toolNames: [...names], withdrawnToolFeedback: [...withdrawnToolFeedback] }) };
}

function invalidOutput(param) { throw new BridgeError(502, 'INVALID_MODEL_OUTPUT', 'Native model output did not satisfy the requested contract.', param); }
export function completion(selection, blocks, reason, usage, contract) {
  if (!reason || ['error', 'aborted'].includes(reason.kind)) throw upstreamError(reason?.failure?.code);
  if (!['stop', 'tool-calls', 'max-tokens', 'content-filter'].includes(reason.kind)) invalidOutput('output.finish_reason');
  const text = textOf(blocks);
  const reasoning = blocks.filter(b => b.type === 'reasoning').map(b => b.text).join('');
  if (blocks.some(b => !['text', 'reasoning', 'tool-call'].includes(b.type))) invalidOutput('output.block_type');
  const calls = blocks.filter(b => b.type === 'tool-call').map(b => {
    if (typeof b.id !== 'string' || !b.id.trim() || typeof b.name !== 'string'
      || (!contract.toolNames?.includes(b.name) && !contract.withdrawnToolFeedback?.includes(b.name))) invalidOutput('output.tool_call.identity');
    const terminal = reason.kind.replaceAll('-', '_');
    let argumentsObject;
    try { argumentsObject = JSON.parse(b.arguments); }
    catch { invalidOutput(`output.tool_call.arguments.json_syntax.${terminal}`); }
    if (!object(argumentsObject)) invalidOutput(`output.tool_call.arguments.not_object.${terminal}`);
    return { id: b.id, type: 'function', function: { name: b.name, arguments: b.arguments } };
  });
  if (new Set(calls.map(x => x.id)).size !== calls.length) invalidOutput('output.tool_call.duplicate_id');
  if (contract.choice === 'none' && calls.length) invalidOutput('output.tool_choice');
  if (reason.kind !== 'max-tokens' && (contract.choice === 'required' || contract.requiredName) && !calls.length) invalidOutput('output.tool_choice');
  if (contract.requiredName && calls.some(c => c.function.name !== contract.requiredName)) invalidOutput('output.tool_choice');
  if (contract.json && !calls.length && reason.kind !== 'content-filter') {
    try { if (!object(JSON.parse(text))) invalidOutput('output.json'); } catch { invalidOutput('output.json'); }
  }
  const result = {
    id: `chatcmpl-${randomUUID()}`, object: 'chat.completion', created: Math.floor(Date.now() / 1000), model: selection.model,
    dsh_capabilities: { reasoning_replay: selection.provider === 'deepseek-official' || selection.reasoning_replay === true },
    choices: [{ index: 0, message: { role: 'assistant', content: text || null, ...(reasoning ? { reasoning_content: reasoning } : {}), ...(calls.length ? { tool_calls: calls } : {}) }, finish_reason: reason.kind === 'max-tokens' ? 'length' : reason.kind === 'content-filter' ? 'content_filter' : calls.length ? 'tool_calls' : 'stop', logprobs: null }],
  };
  if (usage) {
    const count = n => Number.isSafeInteger(n) && n >= 0;
    const input = usage.inputTokens, output = usage.outputTokens, cached = usage.cacheReadTokens ?? 0, written = usage.cacheWriteTokens ?? 0;
    if (![input, output, cached, written].every(count)) invalidOutput('output.usage');
    result.usage = { prompt_tokens: input + cached + written, completion_tokens: output, total_tokens: input + cached + written + output,
      ...(usage.cacheReadTokens !== undefined ? { prompt_tokens_details: { cached_tokens: cached } } : {}),
      ...(usage.reasoningTokens !== undefined ? { completion_tokens_details: { reasoning_tokens: usage.reasoningTokens } } : {}) };
  }
  return result;
}
