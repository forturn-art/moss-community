import http from 'node:http';
import { once } from 'node:events';
import { timingSafeEqual, createHash } from 'node:crypto';
import { BridgeError, safeError } from './errors.mjs';
import {executionLimits, modelCapabilities, applyExecutionLimits} from './protocol.mjs';
import {connectionProfile,connectionEndpoint} from './connection-profile.mjs';

const digest = value => createHash('sha256').update(value).digest();
async function streamFrame(res, frame, signal) {
  signal.throwIfAborted();
  const line = JSON.stringify(frame) + '\n';
  if (Buffer.byteLength(line) > 4 * 1024 * 1024) throw new BridgeError(502, 'OUTPUT_TOO_LARGE', 'Native stream frame exceeded the bridge limit.');
  if (!res.write(line)) await once(res, 'drain', {signal});
}
function nativeFacts(metadata) {
  const facts = {};
  for (const [key, source] of [['provider', 'provider'], ['resolved_model', 'model']]) {
    const value = metadata?.[source];
    if (typeof value === 'string' && value.length <= 160 && /^[A-Za-z0-9._:/-]+$/.test(value) && !value.includes('://')) facts[key] = value;
  }
  const version = metadata?.source_version;
  if (typeof version === 'string' && /^native-v1:[a-f0-9]{64}$/.test(version)) facts.native_source_version = version;
  for (const key of ['context_window', 'default_max_tokens']) {
    const value = metadata?.[key];
    if (Number.isSafeInteger(value) && value > 0) facts[key] = value;
  }
  if(metadata?.model_capabilities!==undefined)facts.model_capabilities=modelCapabilities(metadata.model_capabilities);
  const source = metadata?.native_source;
  if (metadata?.provider === 'deepseek-official' && source && !Array.isArray(source)
      && source.source_ref === 'product:deepseek-official'
      && typeof source.source_revision === 'string' && /^native-binding-v1:[a-f0-9]{64}$/.test(source.source_revision)
      && source.kind === 'product' && source.provider === 'deepseek-official'
      && source.protocol === 'openai-chat' && source.scope === 'product'
      && source.configured === true && source.available === true) {
    facts.native_source = Object.fromEntries(['source_ref','source_revision','kind','provider','protocol','scope','configured','available'].map(key => [key,source[key]]));
    const aliases=source.model_aliases;
    if(aliases && typeof aliases==='object' && !Array.isArray(aliases) && Object.keys(aliases).length<=16
       && Object.entries(aliases).every(([key,value])=>typeof value==='string' && key!==value && !(value in aliases)
         && [key,value].every(id=>id.length>0 && id.length<=160 && /^[A-Za-z0-9._:/-]+$/.test(id) && !id.includes('://'))))
      facts.native_source.model_aliases={...aliases};
  }
  return facts;
}
function privateCapacity(value) {
  if (value === undefined) return undefined;
  if (!value || Array.isArray(value) || typeof value !== 'object'
      || Object.keys(value).some(k => !['context_window','default_max_tokens','native_source_version'].includes(k))
      || !Number.isSafeInteger(value.context_window) || value.context_window <= 0
      || typeof value.native_source_version !== 'string' || !/^native-v1:[a-f0-9]{64}$/.test(value.native_source_version)
      || (Object.hasOwn(value,'default_max_tokens') &&
          (!Number.isSafeInteger(value.default_max_tokens) || value.default_max_tokens <= 0))) {
    throw new BridgeError(400,'INVALID_ROUTE','Invalid frozen model capacity.');
  }
  return Object.freeze({...value});
}
export function parseStartupCapacity(raw) {
  if (raw === undefined) return {};
  const bounds = {maxConcurrent:[1,64],maxQueue:[0,256],queueTimeoutMs:[1000,300000],timeoutMs:[1000,350000]};
  let value;
  try { value = JSON.parse(raw); } catch {}
  if (!value || Array.isArray(value) || typeof value !== 'object' ||
      Object.keys(value).length !== 4 || Object.keys(value).some(key => !Object.hasOwn(bounds,key)) ||
      Object.entries(bounds).some(([key,[min,max]]) => !Number.isSafeInteger(value[key]) || value[key] < min || value[key] > max)) {
    throw new BridgeError(503,'INVALID_STARTUP_CAPACITY','Invalid platform startup capacity.');
  }
  return {maxConcurrent:value.maxConcurrent,maxQueue:value.maxQueue,queueTimeoutMs:value.queueTimeoutMs,timeoutMs:value.timeoutMs};
}
function send(res, status, value) {
  if (res.destroyed || res.writableEnded) return;
  res.writeHead(status, { 'content-type': 'application/json', 'cache-control': 'no-store', 'x-content-type-options': 'nosniff', ...(status === 429 ? { 'retry-after': '1' } : {}) });
  res.end(JSON.stringify(value));
}
function errorBody(error) {
  const e = safeError(error);
  return { error: { message: e.message, type: e.status === 400 ? 'invalid_request_error' : 'server_error', code: e.code, param: e.param ?? null } };
}
function abortable(work, signal) {
  signal.throwIfAborted();
  let abort;
  const rejected = new Promise((_, reject) => {
    abort = () => reject(signal.reason);
    signal.addEventListener('abort', abort, { once: true });
  });
  return Promise.race([work, rejected]).finally(() => signal.removeEventListener('abort', abort));
}
async function readBody(req, limit, signal) {
  if (!(req.headers['content-type'] ?? '').toLowerCase().startsWith('application/json')) throw new BridgeError(415, 'CONTENT_TYPE', 'Expected application/json.');
  if (req.headers['content-encoding'] && req.headers['content-encoding'] !== 'identity') throw new BridgeError(415, 'CONTENT_ENCODING', 'Compressed request bodies are not supported.');
  if (Number(req.headers['content-length']) > limit) throw new BridgeError(413, 'BODY_TOO_LARGE', 'Request body exceeded the bridge limit.');
  let bytes = 0;
  const parts = [];
  for await (const part of req) {
    signal.throwIfAborted();
    bytes += part.length;
    if (bytes > limit) throw new BridgeError(413, 'BODY_TOO_LARGE', 'Request body exceeded the bridge limit.');
    parts.push(part);
  }
  try { return JSON.parse(Buffer.concat(parts).toString('utf8')); } catch { throw new BridgeError(400, 'INVALID_JSON', 'Malformed JSON request body.'); }
}

export function createBridgeServer({ runtime, token, instanceId, maxConcurrent = 16, maxQueue = 128, queueTimeoutMs = 120000, timeoutMs = 180000, maxTimeoutMs = 350000, initTimeoutMs = 15000, shutdownMs = 3000, maxBodyBytes = 4 * 1024 * 1024, catalog = [], controlToken }) {
  if (typeof token !== 'string' || token.length < 24 || /[\s\r\n]/.test(token)) throw new BridgeError(503, 'INVALID_TOKEN', 'An internal shared token of at least 24 non-whitespace characters is required.');
  for (const value of [maxConcurrent, timeoutMs, maxTimeoutMs, initTimeoutMs, shutdownMs, maxBodyBytes]) if (!Number.isSafeInteger(value) || value < 1) throw new TypeError('Invalid bridge bound.');
  if (maxConcurrent > 64 || !Number.isSafeInteger(maxQueue) || maxQueue < 0 || maxQueue > 256 || !Number.isSafeInteger(queueTimeoutMs) || queueTimeoutMs < 1 || queueTimeoutMs > 300000) throw new TypeError('Invalid queue bound.');
  if (timeoutMs > maxTimeoutMs || maxTimeoutMs > 350000) throw new TypeError('Invalid deadline bound.');
  // 平台目录：只接受平台可信启动环境传入的精确 {id, provider, model}。桥不读写产品模型配置，
  // 只把目录内的 id 解析成本次快照的 selection；空目录时行为与以前完全一致（仅主模型别名）。
  const MAIN_ALIASES = ['main', 'default', 'product-main'];
  const catalogModels = new Map();
  if (!Array.isArray(catalog)) throw new BridgeError(503, 'INVALID_CATALOG', 'Model catalog must be an array.');
  for (const entry of catalog) {
    if (!entry || typeof entry !== 'object' || typeof entry.id !== 'string' || !entry.id
        || typeof entry.provider !== 'string' || !entry.provider
        || typeof entry.model !== 'string' || !entry.model
        || MAIN_ALIASES.includes(entry.id) || catalogModels.has(entry.id)) {
      throw new BridgeError(503, 'INVALID_CATALOG', 'Model catalog entries require unique id, provider and model, and must not shadow the main-model aliases.');
    }
    catalogModels.set(entry.id, Object.freeze({ id: entry.id, provider: entry.provider, model: entry.model }));
  }
  function requestedSelection(body) {
    const model = body && typeof body === 'object' ? body.model : undefined;
    if (model == null || MAIN_ALIASES.includes(model)) return undefined;
    if (controlExpected !== undefined) throw new BridgeError(400,'MODEL_OVERRIDE','Catalog selection requires the host-only route.');
    const hit = catalogModels.get(model);
    if (!hit) throw new BridgeError(400, 'MODEL_OVERRIDE', 'Model is not in the platform model catalog for this bridge.');
    return hit;
  }
  if (controlToken !== undefined && (typeof controlToken !== 'string' || controlToken.length < 24 || /[\s\r\n]/.test(controlToken) || controlToken === token)) throw new BridgeError(503,'INVALID_CONTROL_TOKEN','A separate host-only control token is required.');
  const expected = digest(`Bearer ${token}`);
  const controlExpected = controlToken === undefined ? undefined : digest(`Bearer ${controlToken}`);
  function privateRoute(body) {
    const invalid = () => { throw new BridgeError(400,'INVALID_ROUTE','Invalid host model route.'); };
    if (!body || Array.isArray(body) || typeof body !== 'object' || Object.keys(body).some(k => !['request','route','withdrawn_tool_feedback','model_capacity','single_request','budget_receipt'].includes(k))) invalid();
    const r = body.route;
    const inherited = r?.connection_source === 'product';
    const keys = inherited ? ['id','provider','model','configuration_revision','connection_source'] : ['id','provider','model','configuration_revision','api_base','api_key'];
    if (!r || Array.isArray(r) || typeof r !== 'object' || keys.some(k=>!Object.hasOwn(r,k)) || Object.keys(r).some(k => ![...keys,'connection_source','execution_limits','model_capabilities',...inherited?[]:['transport']].includes(k))) invalid();
    for (const k of inherited ? ['id','provider','model'] : ['id','provider','model','api_base','api_key']) if (typeof r[k] !== 'string' || !r[k].trim() || /[\r\n]/.test(r[k])) invalid();
    if (!['deepseek-official','glm-official','openai-compatible'].includes(r.provider) || !Number.isSafeInteger(r.configuration_revision) || r.configuration_revision < 0) invalid();
    if(r.connection_source!==undefined&&!['product','tenant_override'].includes(r.connection_source))invalid();
    if (inherited && r.provider !== 'deepseek-official') invalid();
    if (!inherited) {
    try { connectionEndpoint(r.api_base,connectionProfile(r.transport,r.provider)); } catch { invalid(); }
    }
    if (!body.request || Array.isArray(body.request) || typeof body.request !== 'object') invalid();
    if (body.request.model != null && ![r.id,r.model,...MAIN_ALIASES].includes(body.request.model)) invalid();
    executionLimits(r.execution_limits);modelCapabilities(r.model_capabilities);
    return Object.freeze({...r});
  }
  const active = new Map();
  const waiting = [];
  const capacity = () => ({ maxConcurrent, maxQueue, queueTimeoutMs, timeoutMs, active:active.size, waiting:waiting.length });
  function pump() {
    while (!stopping && active.size < maxConcurrent && waiting.length) {
      const entry = waiting.shift();
      entry.cleanup();
      if (!entry.controller.signal.aborted) { active.set(entry.controller, null); entry.resolve(); }
    }
  }
  function acquire(controller) {
    if (!stopping && active.size < maxConcurrent && !waiting.length) { active.set(controller, null); return Promise.resolve(); }
    if (waiting.length >= maxQueue) return Promise.reject(new BridgeError(429, 'QUEUE_FULL', 'Model waiting queue is full.'));
    return new Promise((resolve,reject) => {
      const entry = { controller,resolve,reject };
      const remove = error => { const index=waiting.indexOf(entry); if(index>=0) waiting.splice(index,1); entry.cleanup(); reject(error); };
      const abort = () => remove(controller.signal.reason);
      const timer = setTimeout(() => remove(new BridgeError(429,'QUEUE_TIMEOUT','Model waiting deadline exceeded.')),queueTimeoutMs);
      entry.cleanup = () => { clearTimeout(timer);controller.signal.removeEventListener('abort',abort); };
      controller.signal.addEventListener('abort',abort,{once:true});waiting.push(entry);
      if(controller.signal.aborted) abort();
    });
  }
  let stopping = false, ready = false, metadata, initializing, closing;

  async function initialize() {
    if (initializing) return initializing;
    if (stopping) throw new BridgeError(503, 'STOPPING', 'Bridge is stopping.');
    if (runtime.requiresTenantConnection) {
      // The bridge is listening; each model is selected by its tenant at request time.
      ready = true;
      metadata = null;
      return metadata;
    }
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(new BridgeError(503, 'INITIALIZATION_TIMEOUT', 'Native model initialization timed out.')), initTimeoutMs);
    const work = (async () => {
      let snapshot;
      try {
        snapshot = await runtime.snapshot(controller.signal);
        controller.signal.throwIfAborted();
        if (stopping) throw new BridgeError(503, 'STOPPING', 'Bridge is stopping.');
        metadata = snapshot.metadata;
        ready = true;
        return metadata;
      } finally { await snapshot?.close(); }
    })();
    // A stuck initialization retains this shared promise until underlying work settles.
    initializing = abortable(work, controller.signal).catch(e => { ready = false; throw e; });
    work.finally(() => { clearTimeout(timer); initializing = undefined; }).catch(() => {});
    return initializing;
  }

  const server = http.createServer(async (req, res) => {
    const selectionOnly = req.url === '/runtime/selection';
    const streaming = req.url === '/runtime/stream';
    const internal = req.url === '/runtime/completions' || selectionOnly || streaming;
    const authExpected = internal ? controlExpected : expected;
    if (!authExpected || !timingSafeEqual(digest(req.headers.authorization ?? ''), authExpected)) { send(res, 401, errorBody(new BridgeError(401, 'UNAUTHORIZED', 'Internal bearer token required.'))); req.resume(); return; }
    if (stopping) { send(res, 503, { ready: false }); req.resume(); return; }
    if (req.url === '/runtime/capacity') {
      if (req.method === 'GET') { send(res,200,capacity());return; }
      if (req.method !== 'PUT') {send(res,405,errorBody(new BridgeError(405,'METHOD_NOT_ALLOWED','GET or PUT required.')));req.resume();return;}
      const controller=new AbortController();
      const timer=setTimeout(()=>controller.abort(new BridgeError(408,'TIMEOUT','Capacity request timed out.')),1000);
      try {
        const body=await abortable(readBody(req,1024,controller.signal),controller.signal);
        const bounds={maxConcurrent:[1,64],maxQueue:[0,256],queueTimeoutMs:[1000,300000],timeoutMs:[1000,maxTimeoutMs]};
        if (!body || Array.isArray(body) || typeof body!=='object' || Object.keys(body).some(key=>!bounds[key] || !Number.isSafeInteger(body[key]) || body[key]<bounds[key][0] || body[key]>bounds[key][1])) throw new BridgeError(400,'INVALID_CAPACITY','Invalid runtime capacity.');
        maxConcurrent=body.maxConcurrent??maxConcurrent;maxQueue=body.maxQueue??maxQueue;queueTimeoutMs=body.queueTimeoutMs??queueTimeoutMs;timeoutMs=body.timeoutMs??timeoutMs;
        pump();send(res,200,capacity());
      } catch(e) {send(res,safeError(e).status,errorBody(e));if(!req.complete)req.destroy();}
      finally {clearTimeout(timer);}
      return;
    }
    if (req.method === 'GET' && req.url === '/health') {
      try { await initialize(); send(res, 200, { ready, main_model: metadata, ...(instanceId === undefined ? {} : { instance_id: instanceId }) }); }
      catch (e) { send(res, 503, { ready: false, ...errorBody(e) }); }
      return;
    }
    if (req.url !== '/v1/chat/completions' && !internal) { send(res, 404, errorBody(new BridgeError(404, 'NOT_FOUND', 'Unknown bridge route.'))); req.resume(); return; }
    if (req.method !== 'POST') { send(res, 405, errorBody(new BridgeError(405, 'METHOD_NOT_ALLOWED', 'POST required.'))); req.resume(); return; }
    const deadlineHeader = req.headers['x-dsh-execution-timeout-ms'];
    if (deadlineHeader !== undefined && (typeof deadlineHeader !== 'string' || !/^[1-9][0-9]*$/.test(deadlineHeader) || !Number.isSafeInteger(Number(deadlineHeader)) || Number(deadlineHeader) > maxTimeoutMs)) {
      send(res, 400, errorBody(new BridgeError(400, 'INVALID_DEADLINE', 'Invalid internal execution deadline.'))); req.resume(); return;
    }
    const requestTimeoutMs = deadlineHeader === undefined ? timeoutMs : Number(deadlineHeader);
    const controller = new AbortController();
    const { signal } = controller;
    const timer = setTimeout(() => controller.abort(new BridgeError(504, 'TIMEOUT', 'Model request exceeded the bridge deadline.')), requestTimeoutMs);
    const disconnect = () => { if (!res.writableEnded) controller.abort(new BridgeError(499, 'CLIENT_DISCONNECTED', 'Client disconnected.')); };
    res.on('close', disconnect);
    try { await acquire(controller); signal.throwIfAborted(); }
    catch(e) { clearTimeout(timer);active.delete(controller);res.off('close',disconnect);send(res,safeError(e).status,errorBody(e));req.resume();pump();return; }
    const work = (async () => {
      let snapshot;
      try {
        const envelope = await readBody(req, maxBodyBytes, signal);
        signal.throwIfAborted();
        if (selectionOnly && (!envelope || Array.isArray(envelope) || typeof envelope !== 'object'
          || Object.keys(envelope).some(k=>!['request','route'].includes(k))
          || !envelope.request || Array.isArray(envelope.request) || typeof envelope.request !== 'object'
          || Object.keys(envelope.request).some(k=>k!=='model')
          || (envelope.route === undefined && envelope.request.model != null && !MAIN_ALIASES.includes(envelope.request.model)))) {
          throw new BridgeError(400,'INVALID_ROUTE','Selection accepts only a host model reference.');
        }
        const withdrawnToolFeedback = envelope?.withdrawn_tool_feedback;
        if (withdrawnToolFeedback !== undefined && (!streaming || !internal
          || !Array.isArray(withdrawnToolFeedback) || withdrawnToolFeedback.length > 5
          || new Set(withdrawnToolFeedback).size !== withdrawnToolFeedback.length
          || withdrawnToolFeedback.some(name => !['read_project_doc','find_business_tools','find_files','use_resource','use_capability'].includes(name))))
          throw new BridgeError(400,'INVALID_ROUTE','Historical refusal feedback is a private streaming contract.');
        const defaultStream = (streaming || req.url === '/runtime/completions') && envelope?.route === undefined;
        if (defaultStream && (!envelope || Array.isArray(envelope) || typeof envelope !== 'object'
          || Object.keys(envelope).some(k => !['request','withdrawn_tool_feedback','model_capacity','single_request','budget_receipt'].includes(k))
          || !envelope.request || Array.isArray(envelope.request) || typeof envelope.request !== 'object'
          || ['route','transport','api_key','api_base','provider','tenant_id','account_id','configuration_revision','connection_source','model_capacity','context_window','default_max_tokens','native_source_version','single_request','model_request_limit','execution_limits','model_capabilities','budget_receipt'].some(k => k in envelope.request)
          || (envelope.request.model != null && !MAIN_ALIASES.includes(envelope.request.model)))) {
          throw new BridgeError(400, 'INVALID_ROUTE', 'Default streaming accepts only a host main model request.');
        }
        const capacity = internal && !selectionOnly ? privateCapacity(envelope?.model_capacity) : undefined;
        const route = internal && !defaultStream && (!selectionOnly || envelope.route !== undefined) ? privateRoute(envelope) : undefined;
        let body = internal ? envelope.request : envelope;
        if(body?.format!==undefined&&(!internal||!streaming||body.format!=='dsh-native-v1'))
          throw new BridgeError(400,'PRIVATE_FORMAT_FORBIDDEN','Native requests require the authenticated internal stream.');
        if (!internal && body && typeof body === 'object' && ['route','transport','api_key','api_base','provider','tenant_id','account_id','configuration_revision','connection_source','model_capacity','context_window','default_max_tokens','native_source_version','single_request','model_request_limit','execution_limits','model_capabilities','budget_receipt'].some(k => k in body)) throw new BridgeError(400,'PRIVATE_ROUTE_FORBIDDEN','Private model routing fields are not accepted here.');
        const singleRequest = internal ? envelope?.single_request : undefined;
        if (singleRequest !== undefined && singleRequest !== true) throw new BridgeError(400,'INVALID_ROUTE','Invalid host request restriction.');
        snapshot = await runtime.snapshot(signal, route === undefined ? requestedSelection(body) : Object.freeze({id:route.id,provider:route.provider,model:route.model}), route === undefined || route.connection_source === 'product' ? undefined : Object.freeze({api_base:route.api_base,api_key:route.api_key,...route.transport?{transport:connectionProfile(route.transport,route.provider)}:{}}), route?.model_capabilities);
        signal.throwIfAborted();
        if (singleRequest && snapshot.supplier_request_contract !== 'single-fetch-v1') {
          throw new BridgeError(400,'UNSUPPORTED_REQUEST_LIMIT','The selected adapter cannot guarantee one supplier request.');
        }
        if (selectionOnly) {
          return nativeFacts(snapshot.metadata);
        }
        if (capacity) {
          const actual = nativeFacts(snapshot.metadata);
          if (['context_window','default_max_tokens','native_source_version'].some(key => capacity[key] !== actual[key])) {
            throw new BridgeError(409,'MODEL_SNAPSHOT_CHANGED','Frozen model capacity changed before dispatch.');
          }
        }
        body=applyExecutionLimits(body,route?.execution_limits,snapshot.metadata);
        if(body.format==='dsh-native-v1'){
          if(!snapshot.metadata.model_capabilities?.source?.startsWith('dsh-native-v1:')||typeof snapshot.validateRequest!=='function')
            throw new BridgeError(400,'UNSUPPORTED_NATIVE_ROUTE','Native protocol is not available on this frozen source.');
          await snapshot.validateRequest(body,signal);
        }
        let budgetEstimate;
        if(route?.execution_limits?.context_budget!==undefined){
          const receipt=envelope?.budget_receipt;
          if(receipt!==undefined&&body.format!=='dsh-native-v1'){
            const invalid=()=>{throw new BridgeError(409,'MODEL_BUDGET_UNAVAILABLE','Trusted native budget receipt is invalid.');};
            if(!receipt||typeof receipt!=='object'||Array.isArray(receipt)||Object.keys(receipt).some(k=>!['basis','input_tokens','output_reserve','total_tokens','policy_hash','policy_revision','native_source_version'].includes(k))
                || !['dsh-native-usage','dsh-native-estimated'].includes(receipt.basis)
                || receipt.policy_hash!==route.execution_limits.policy_hash || receipt.policy_revision!==route.execution_limits.policy_revision
                || receipt.native_source_version!==snapshot.metadata.source_version
                || !['input_tokens','output_reserve','total_tokens'].every(k=>Number.isSafeInteger(receipt[k])&&receipt[k]>=0)
                || receipt.output_reserve!==(body.max_tokens??snapshot.metadata.default_max_tokens)
                || receipt.total_tokens!==receipt.input_tokens+receipt.output_reserve)invalid();
            budgetEstimate=Object.fromEntries(['basis','input_tokens','output_reserve','total_tokens'].map(k=>[k,receipt[k]]));
          }else{
            if(typeof snapshot.estimateRequest!=='function'&&typeof runtime.estimateRequest!=='function')throw new BridgeError(409,'MODEL_BUDGET_UNAVAILABLE','Native request estimation is unavailable.');
            budgetEstimate=await (snapshot.estimateRequest?snapshot.estimateRequest(body,signal):runtime.estimateRequest(body,snapshot.metadata));
          }
          if(!Number.isSafeInteger(budgetEstimate?.total_tokens)||budgetEstimate.total_tokens<0)throw new BridgeError(409,'MODEL_BUDGET_UNAVAILABLE','Native request estimation is unavailable.');
          if(budgetEstimate.total_tokens>route.execution_limits.context_budget)throw new BridgeError(400,'CONTEXT_WINDOW_EXCEEDED','Estimated request and output exceed the managed budget.');
        }

        const routing = route === undefined ? undefined : {configuration_revision:route.configuration_revision,requested_model:body.model ?? 'main',resolved_model:route.model,provider_reported_model:null,connection_source:route.connection_source ?? 'tenant_override',...(budgetEstimate?{budget_estimate:budgetEstimate}:{})};
        if (streaming) {
          if (snapshot.streaming_contract !== 'native-chunks-v1') throw new BridgeError(400, 'UNSUPPORTED_OPTION', 'The selected provider has no native stream contract.');
          res.writeHead(200, {'content-type': 'application/x-ndjson', 'cache-control': 'no-store', 'x-content-type-options': 'nosniff'});
          await streamFrame(res, {type: 'start', schema_version: 1, model_snapshot: nativeFacts(snapshot.metadata), routing: routing ?? {}}, signal);
        }
        const result = await snapshot.complete(body, signal, {managedPolicy:route?.execution_limits!==undefined,...streaming?{onChunk: chunk => streamFrame(res, {type: 'chunk', chunk}, signal), withdrawnToolFeedback}:{}});
        return route === undefined ? result : {...result,routing:{configuration_revision:route.configuration_revision,requested_model:body.model ?? 'main',resolved_model:route.model,provider_reported_model:result.provider_reported_model ?? null,connection_source:route.connection_source ?? 'tenant_override',...(budgetEstimate?{budget_estimate:budgetEstimate}:{})}};
      } finally { await snapshot?.close(); }
    })();
    active.set(controller, work);
    work.finally(() => { active.delete(controller); clearTimeout(timer); res.off('close', disconnect); pump(); }).catch(() => {});
    try {
      const result = await abortable(work, signal);
      if (streaming) {
        await streamFrame(res, {type: 'result', result}, signal);
        res.end();
      } else send(res, 200, result);
    }
    catch (e) {
      const error = signal.aborted ? signal.reason : safeError(e);
      if (res.headersSent) {
        if (!res.destroyed && !res.writableEnded) res.end(JSON.stringify({type: 'error', ...errorBody(safeError(error))}) + '\n');
        return;
      }
      if (!req.complete) {
        // Deliver the error, then wake a body iterator blocked waiting for more bytes.
        res.setHeader('connection', 'close');
        res.once('finish', () => req.destroy());
      }
      send(res, safeError(error).status, errorBody(error));
      req.resume();
    }
  });
  server.requestTimeout = maxTimeoutMs;
  server.headersTimeout = Math.min(10000, timeoutMs);
  server.keepAliveTimeout = 1000;
  server.maxConnections = 384;
  server.on('clientError', (_error, socket) => { socket.end('HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n'); });
  return {
    initialize,
    address: () => server.address(),
    listen: port => new Promise((resolve, reject) => {
      server.once('error', reject);
      server.listen(port, '127.0.0.1', () => { server.off('error', reject); resolve(); });
    }),
    close() {
      if (closing) return closing;
      stopping = true; ready = false;
      closing = (async () => {
        const stopped = new Promise(resolve => server.close(resolve));
        for (const entry of [...waiting]) entry.controller.abort(new BridgeError(503,'STOPPING','Bridge is stopping.'));
        for (const controller of active.keys()) controller.abort(new BridgeError(503, 'STOPPING', 'Bridge is stopping.'));
        let timer;
        await Promise.race([Promise.allSettled([...active.values(), ...(initializing ? [initializing] : [])]), new Promise(resolve => { timer = setTimeout(resolve, shutdownMs); })]);
        clearTimeout(timer);
        server.closeAllConnections();
        await stopped;
        await runtime.close?.();
      })();
      return closing;
    },
  };
}
