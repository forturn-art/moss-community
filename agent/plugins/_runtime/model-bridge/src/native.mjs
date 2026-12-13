import {constants} from 'node:fs';
import { pathToFileURL } from 'node:url';
import { readFile, mkdtemp, writeFile, rm, realpath, open } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { createHash, createHmac, randomBytes } from 'node:crypto';
import { BridgeError, upstreamError } from './errors.mjs';
import { translateRequest, translateNativeRequest, completion, freeze, modelCapabilities, estimateRequestBudget } from './protocol.mjs';

import {resolveInstallation,readCredentialSnapshot,mergeConfigLayers,protectNativeImports} from './config-snapshot.mjs';
import {createChatProvider} from './chat-provider.mjs';
import { compatibleSnapshot,deliver } from './compatible.mjs';

const NAME = 'plugin-model-bridge';
const allowed = new Set(['dsh-llm', 'dsh-agent-default-model', 'dsh-settings-file', 'dsh-credentials-local', 'dsh-llm-deepseek', 'dsh-llm-deepseek-api-key', 'dsh-settings', 'dsh-llm-pi-ai', 'dsh-deepseek-llm-api-extensions'].map(x => '@deepseek-ai/' + x));
const fail = (code, message) => { throw new BridgeError(503, code, message); };
async function optionalText(filename) {
  try { return await readFile(filename, 'utf8'); } catch (e) { if (e.code === 'ENOENT') return undefined; throw e; }
}
async function insideHome(filename, home) {
  const resolved = path.resolve(filename);
  const actual = await realpath(resolved).catch(e => { if (e.code === 'ENOENT') return resolved; throw e; });
  const canonicalHome = await realpath(home);
  if (actual !== canonicalHome && !actual.startsWith(canonicalHome + path.sep)) fail('EXTERNAL_CONFIG', 'Model settings and credentials must belong to the product runtime home.');
  return resolved;
}

/** Native code resolves only from the approved standalone installation. */
export async function createNativeRuntime({ productRoot, installationRoot }) {
  if (!productRoot || !path.isAbsolute(productRoot)) fail('INVALID_PRODUCT_ROOT', 'DSH_PRODUCT_ROOT must be an absolute product directory.');
  const requiresTenantConnection = true;
  const root = await realpath(productRoot);
  const home = await realpath(path.join(root, 'sandbox/dsh-home'));
  const profile = path.join(home, 'profiles/headless');
  const anchor = path.join(profile, 'package.json');
  await readFile(anchor, 'utf8'); // Never materialize or repair a profile.
  process.env.DSH_HOME = home;
  process.chdir(path.join(root, 'sandbox'));
  const installation=await resolveInstallation({productRoot:root,installationRoot});
  const fence=protectNativeImports(installation.root);
  const load=installation.load;
  const nativeAnchor=installation.anchor;
  try {
  // Retain the fence until every in-flight import settles, including failures.
  const modules = await Promise.allSettled([
    load('@deepseek-ai/dsh-app-boot'), load('@deepseek-ai/cordis-plugin-include'), load('js-yaml'),
    load('@deepseek-ai/dsh-llm'), load('@deepseek-ai/dsh-credentials-local'),load('@deepseek-ai/dsh-credentials'),load('@deepseek-ai/dsh-llm-deepseek-api-key'),load('eventsource-parser'),
  ]);
  const rejected=modules.find(result=>result.status==='rejected');if(rejected)throw rejected.reason;
  const [boot,include,yaml,llm,credentialModule,credentialCore,deepseek,parser]=modules.map(result=>result.value);
  const llmPackage = await installation.metadata('@deepseek-ai/dsh-llm');
  if (llmPackage.version !== installation.version) fail('INVALID_NATIVE_INSTALLATION', 'Installed LLM package does not match the approved standalone DSH.');
  const installationInfo=freeze({root:installation.root,version:installation.version,llm:llmPackage});
  const launchEnvironment = {get:() => undefined, getFrom:() => undefined};
  const meter=await load('@deepseek-ai/dsh-token-meter/estimate');
  const nativeDeepseek=await load('@deepseek-ai/dsh-llm-deepseek');
  const attachmentsModule=await load('@deepseek-ai/dsh-attachment-local');
  // Native credential precedence depends on retaining the unflattened launch snapshot.
  const contexts = new Set();
  // Restart conservatively invalidates versions; no secret or secret digest is public.
  const versionKey = randomBytes(32);
  const canonical = value => Array.isArray(value) ? value.map(canonical)
    : value && typeof value === 'object' ? Object.fromEntries(Object.keys(value).sort().map(key => [key, canonical(value[key])])) : value;
  let stopped = false;

  async function compose() {
    const manifest = boot.readProfileManifest(NAME, profile);
    const bundles = manifest.dsh?.profile?.bundles ?? [];
    if (!Array.isArray(bundles)) fail('INVALID_PROFILE', 'Invalid product profile manifest.');
    const layers = [];
    for (const name of bundles) {
      const dir = boot.resolveBundleDir(NAME, name, pathToFileURL(nativeAnchor).href, profile);
      const pkg = JSON.parse(await readFile(path.join(dir, 'package.json'), 'utf8'));
      if (typeof pkg.dsh?.bundle?.patch !== 'string') fail('INVALID_BUNDLE', 'Product bundle does not declare a patch.');
      const patchPath = path.join(dir, pkg.dsh.bundle.patch);
      const patches = boot.loadOverlayPatches(NAME, patchPath);
      if (name === '@deepseek-ai/dsh-headless' && patchPath === await installation.resolve('@deepseek-ai/dsh-headless/cordis.patch.yml')) {
        // rc.5 drops the file-backed interactive store for one-shot CLI jobs.
        // The long-lived bridge supplies its own read-only CredentialProvider.
        // Preserve every restriction from the root, other bundles and user patches.
        layers.push(patches.filter(patch => !(patch.id === 'credentials' && patch.disabled === true && Object.keys(patch).length === 2)));
      } else {
        layers.push(patches);
      }
    }
    layers.push(boot.loadOptionalPatches(NAME, path.join(profile, 'cordis.patch.yml')) ?? []);
    layers.push(boot.loadOptionalPatches(NAME, path.join(home, 'cordis.patch.yml')) ?? []);
    const rootEntries = yaml.load(await readFile(path.join(profile, 'cordis.yml'), 'utf8'), { schema: include.entryListSchema });
    if (!Array.isArray(rootEntries)) fail('INVALID_PROFILE', 'Product config root must be an entry list.');
    // Same native patch algorithm as SDK/CLI boot, without loadProfile's writes/healing.
    const entries = include.applyEntryPatches(rootEntries, layers.flat(), () => fail('INVALID_PATCH', 'A product configuration patch could not be applied.'));
    const projection = [];
    for (const row of entries) {
      if (row.group && Array.isArray(row.config) && row.config.some(x => allowed.has(x.name))) fail('UNSUPPORTED_COMPOSITION', 'Grouped model-service configuration is not supported.');
      if (!allowed.has(row.name)) continue;
      const entry = structuredClone(row);
      if (['@deepseek-ai/dsh-settings-file','@deepseek-ai/dsh-settings','@deepseek-ai/dsh-credentials-local'].includes(entry.name)) {
        const config = entry.config ?? {};
        if (config.__jsExpr) fail('UNSUPPORTED_COMPOSITION', 'Dynamic settings storage locations are not supported.');
        if (config.dshHome !== undefined) await insideHome(config.dshHome, home);
        const filename = config.path ?? path.join(config.dshHome ?? home, entry.name.includes('settings') ? 'settings.yaml' : '.credentials.yaml');
        if (typeof filename !== 'string') fail('UNSUPPORTED_COMPOSITION', 'Dynamic settings storage locations are not supported.');
        entry.config = { ...config, path: await insideHome(filename, home), dshHome: home, watch: false };
      }
      projection.push(entry);
    }
    return projection;
  }

  // connectionOverride is host-private input, never an ordinary chat payload.
  // This first connection override adapter is DeepSeek; other routes keep their
  // existing native behavior until their own connection contract is verified.
  async function snapshot(signal, requestedSelection = undefined, connectionOverride = undefined, capabilityInput = undefined) {
    const capability=modelCapabilities(capabilityInput);
    if (stopped) fail('STOPPING', 'Bridge is stopping.');
    signal?.throwIfAborted();
    if (requiresTenantConnection && (!requestedSelection || !connectionOverride)) {
      fail('MISSING_CREDENTIAL', 'Configure a tenant model connection before use.');
    }
    if (['glm-official', 'openai-compatible'].includes(requestedSelection?.provider)) {
      const createParser=parser.createParser;
      return compatibleSnapshot(requestedSelection, connectionOverride, {
        createParser, capability, versionKey,
      });
    }
    let connection;
    if (connectionOverride !== undefined) {
      let endpoint;
      try { endpoint = new URL(connectionOverride?.api_base); } catch {}
      if (!connectionOverride || typeof connectionOverride !== 'object' || Array.isArray(connectionOverride)
          || Object.keys(connectionOverride).some(key => !['api_base', 'api_key'].includes(key))
          || typeof connectionOverride.api_key !== 'string' || !/^[\x21-\x7e]+$/.test(connectionOverride.api_key)
          || typeof connectionOverride.api_base !== 'string' || !endpoint
          || !['http:', 'https:'].includes(endpoint.protocol) || endpoint.username || endpoint.password || endpoint.search || endpoint.hash) {
        throw new BridgeError(400, 'INVALID_CONNECTION', 'A connection snapshot requires a supported API address and a non-empty credential.');
      }
      if (requestedSelection?.provider !== 'deepseek-official') {
        throw new BridgeError(400, 'UNSUPPORTED_CONNECTION_PROVIDER', 'Connection snapshots are not supported for this provider.');
      }
      connection = Object.freeze({ api_base: connectionOverride.api_base.replace(/\/+$/u, ''), api_key: connectionOverride.api_key });
    }
    const composed=await compose();
    const entryOf=names=>composed.find(entry=>names.includes(entry.name));
    const enabled=entry=>!!entry&&!entry.disabled;
    for(const names of [['@deepseek-ai/dsh-llm'],['@deepseek-ai/dsh-agent-default-model'],['@deepseek-ai/dsh-credentials-local']])if(!enabled(entryOf(names)))fail('MISSING_NATIVE_SERVICE','Required product model service is disabled or unavailable.');
    const document = {};
    const namespaces={};
    for(const [namespace,names]of Object.entries({
      'agent-default-model':['@deepseek-ai/dsh-agent-default-model'],
      'llm-deepseek':['@deepseek-ai/dsh-llm-deepseek','@deepseek-ai/dsh-llm-deepseek-api-key'],
      'llm-pi-ai':['@deepseek-ai/dsh-llm-pi-ai'],
    })){
      const overlay=document[namespace];if(overlay!==undefined&&(!overlay||typeof overlay!=='object'||Array.isArray(overlay)))fail('INVALID_SETTINGS','Product model settings must be an object.');
      namespaces[namespace]=mergeConfigLayers(enabled(entryOf(names))?entryOf(names).config??{}:{},overlay);
    }
    const keyRef='TASK_MODEL_SNAPSHOT_KEY';
    if(connection)namespaces['llm-deepseek']=mergeConfigLayers(namespaces['llm-deepseek'],{baseURL:connection.api_base,apiKeyEnv:keyRef});
    const environment=connection?{
      get:name=>name===keyRef?{value:connection.api_key,source:'process'}:launchEnvironment.get(name),
      getFrom:(name,sources)=>name===keyRef?(sources.includes('process')?{value:connection.api_key,source:'process'}:undefined):launchEnvironment.getFrom(name,sources),
    }:launchEnvironment;
    const SnapshotCredentials=await readCredentialSnapshot({filename:null,home,launchEnvironment:environment,credentialRefs:[keyRef],CredentialProvider:credentialCore.CredentialProvider,parseCredentialsDocument:credentialModule.parseCredentialsDocument,renderFlatLayoutMigration:credentialModule.renderFlatLayoutMigration});
    const entries=[{...entryOf(['@deepseek-ai/dsh-llm'])},
      {id:'agent-default-model',name:'@deepseek-ai/dsh-agent-default-model',config:namespaces['agent-default-model']},
      ...(enabled(entryOf(['@deepseek-ai/dsh-llm-pi-ai']))?[{id:'llm-pi-ai',name:'@deepseek-ai/dsh-llm-pi-ai',config:namespaces['llm-pi-ai']}]:[])];
    const temporary = await mkdtemp(path.join(tmpdir(), 'dsh-model-bridge-'));
    const empty = path.join(temporary, 'cordis.yml');
    // Only an empty root ever goes to disk. Config patches stay in memory.
    await writeFile(empty, '[]\n', { mode: 0o400 });
    let ctx, chatProvider, chatRegistration, nativeAdapter, attachmentStore, used = false, disposed = false, preparedNative;
    const close = async () => {
      if (disposed) return;
      disposed = true;
      contexts.delete(close);
      try { chatProvider?.close();await ctx?.fiber.dispose(); } finally { await rm(temporary, { recursive: true, force: true }); }
    };
    try {
      ctx = await boot.boot(NAME, empty, [{ insert: entries }], async context => {
        // SDK diagnostics may contain provider payloads; no exporter receives them.
        context.logger.exporters.clear();
        context.logger.bufferSize = 0;
        context.provide('launchEnvironment',environment);
        await context.plugin(SnapshotCredentials);
      }, pathToFileURL(nativeAnchor).href);
      contexts.add(close);
      if (stopped) fail('STOPPING', 'Bridge is stopping.');
      signal?.throwIfAborted();
      for (const service of ['llm', 'agentDefaultModel', 'credentials']) if (!ctx.get(service)) fail('MISSING_NATIVE_SERVICE', 'Required product model service is unavailable.');
      // 平台目录选出的显式模型：只在调用方给出 provider+model 时替换本次快照的
      // selection；缺省仍是产品主模型。不改变 DSH 主模型配置，也不写回。
      const selection = requestedSelection === undefined
        ? freeze(ctx.agentDefaultModel.currentSelection())
        : freeze({ provider: requestedSelection.provider, model: requestedSelection.model,
                   ...(requestedSelection.id === undefined ? {} : { catalogId: requestedSelection.id }) });
      if (!selection.provider || !selection.model) fail(
        'MISSING_MAIN_MODEL',
        requestedSelection === undefined ? 'Product main model is not configured.' : 'Requested model selection is incomplete.');
      const config=selection.provider==='deepseek-official'?namespaces['llm-deepseek']:namespaces['llm-pi-ai']?.providers?.[selection.provider];
      if(!config)fail('MISSING_PROVIDER','Product main-model provider is not configured.');
      let effective;
      if(selection.provider==='deepseek-official'){
        if(!enabled(entryOf(['@deepseek-ai/dsh-llm-deepseek','@deepseek-ai/dsh-llm-deepseek-api-key'])))fail('NO_ADAPTER','Product model provider is disabled or unavailable.');
        const baseURL=config.baseURL??environment.get('DEEPSEEK_BASE_URL')?.value??'https://api.deepseek.com';
        effective=deepseek.resolveAdapterOptions({...config,baseURL},environment);
        // Older product catalogs predate modality metadata and replace the
        // complete factory catalog. Fill absent facts from this same installed
        // official adapter; explicit restrictions and custom channels stay exact.
        const endpoint=new URL(baseURL);
        if(endpoint.origin==='https://api.deepseek.com' && ['', '/v1'].includes(endpoint.pathname.replace(/\/+$/u,''))){
          const aliases={'deepseek-v4-flash':'deepseek-flash'};
          const factory=deepseek.resolveAdapterOptions({baseURL},environment).models;
          const declared=id=>factory.find(row=>row.id===(aliases[id]??id));
          const raw=Array.isArray(config.models)?config.models:[];
          const models=effective.models.map(row=>{
            const original=raw.find(item=>item.id===row.id),defaults=declared(row.id);
            return original && !Object.hasOwn(original,'inputModalities') && defaults
              ? {...row,inputModalities:[...defaults.inputModalities]} : row;
          });
          const defaults=declared(selection.model);
          if(defaults && !models.some(row=>row.id===selection.model)){
            const inherited=models.find(row=>aliases[row.id]===selection.model);
            models.push({...defaults,...inherited,id:selection.model,
              contextWindow:inherited?.contextWindow??effective.defaultContextWindow,
              maxTokens:inherited?.maxTokens??effective.maxTokens});
          }
          effective={...effective,models};
        }
        effective={...effective,...effective.defaults};
      }
      const ref=effective?.apiKeyEnv??config.apiKeyEnv;
      if(ref===undefined)fail('UNSUPPORTED_CREDENTIAL_SOURCE','This bridge requires an explicit product credential reference.');
      const hit=await ctx.credentials.resolve(ref);
      if(!hit)fail('MISSING_CREDENTIAL','Product runtime main-model credential is unavailable.');
      llm.assertUsableApiKey(hit.value,NAME,ref);
      if(effective){
        const identityPath=await insideHome(path.join(home,'.anonymous-user-id'),home);
        let anonymous,descriptor;
        try{descriptor=await open(identityPath,constants.O_RDONLY|constants.O_NOFOLLOW);if(!(await descriptor.stat()).isFile())fail('EXTERNAL_CONFIG','Product identity must be a regular file.');anonymous=await descriptor.readFile('utf8');}catch(error){if(error.code!=='ENOENT')throw error;}finally{await descriptor?.close();}
        if(!anonymous?.trim())fail('MISSING_PRODUCT_IDENTITY','Product anonymous identity must already exist before read-only model use.');
        chatProvider=createChatProvider({llm,createParser:parser.createParser,selection,effective,credential:hit,userId:anonymous.trim()});
        chatRegistration=ctx.llm.registerAdapter(['deepseek-official'],chatProvider.adapter);
        // This request-local adapter is an additional internal protocol. The
        // product default and ordinary Chat provider remain unchanged.
        nativeAdapter=new nativeDeepseek.DeepSeekAdapter({
          options:()=>effective,resolveAuth:async()=>({headers:{authorization:'Bearer '+hit.value}}),
          resolveUserId:()=>anonymous.trim(),resolveAttachments:()=>attachmentStore,
          // Public transport seam: this bounded channel is inline-only. No
          // provider Files writes, durable upload index, or stale-file retry.
          resolveFiles:()=>new nativeDeepseek.DeepSeekFileStore({
            index:new nativeDeepseek.DeepSeekUploadIndex(path.join(temporary,'inline-only-files.json')),
            fetch:async()=>new Response('{"error":{"type":"not_found_error","message":"Inline image channel"}}',{status:404,headers:{'content-type':'application/json'}}),
          }),
          prepareExtensions:async()=>({fields:{},accept:async()=>{}}),
          onReplayDegrade:()=>{throw new BridgeError(400,'NATIVE_REPLAY_INVALID','Native replay could not be preserved.');},
        });
      }
      const resolved=await ctx.llm.resolveCallConfig(selection,signal);
      const modelInfo = await ctx.llm.resolveModelInfo(selection.provider, selection.model, signal);
      const nativeModelInfo=nativeAdapter?await nativeAdapter.resolveModel(selection.provider,selection.model,signal):undefined;
      const modelCapacity = {};
      for (const [key, value] of [['context_window', modelInfo?.context?.contextWindow],
          ['default_max_tokens', modelInfo?.defaultMaxTokens]]) {
        if (Number.isSafeInteger(value) && value > 0) modelCapacity[key] = value;
      }
      // Versioned source identity carries only adapter-owned projection facts;
      // the existing public capability DTO preserves it across the host.
      const capabilitySource=nativeAdapter?'dsh-native-v1:'+encodeURIComponent(selection.provider)+'/'+encodeURIComponent(selection.model)
        +(['in-history','addition-only'].includes(nativeModelInfo.toolUpdate)?';tu='+nativeModelInfo.toolUpdate:'')
        +(nativeModelInfo.systemPromptUpdate==='in-history'?';su=in-history':''):'dsh:'+selection.provider+'/'+selection.model;
      const nativeCapability=modelCapabilities({source:capabilitySource,verified:true,
        ...(modelInfo?.context?.contextWindow?{context_window:modelInfo.context.contextWindow}:{}),
        ...(modelInfo?.defaultMaxTokens?{adapter_default_output_guard:modelInfo.defaultMaxTokens}:{}),
        ...(modelInfo?.inputModalities?{input_modalities:modelInfo.inputModalities.filter(x=>['text','image'].includes(x))}:{}),
        ...(modelInfo?.reasoning?.efforts?{reasoning_efforts:modelInfo.reasoning.efforts.map(x=>x.id)}:{})});
      if(capability?.context_window && modelCapacity.context_window && capability.context_window!==modelCapacity.context_window)fail('MODEL_SNAPSHOT_CHANGED','Capability source changed.');
      const capabilities=nativeCapability;
      const sourceVersion='native-v1:'+createHmac('sha256',versionKey).update(JSON.stringify(canonical({selection,resolved,effective,config,modelCapacity,capabilities,nativeModelInfo,credential:hit.value}))).digest('hex');
      if(capability?.source_version && capability.source_version!==sourceVersion)fail('MODEL_SNAPSHOT_CHANGED','Capability source changed.');
      const transport = chatProvider
        ? {kind:'dsh-public-llm-adapter',implementation:'direct-fetch',parser:'compatible.streamResponse'}
        : {kind:'dsh-public-llm-adapter',implementation:'@deepseek-ai/dsh-llm-pi-ai'};
      // Persistent binding identity uses public configuration facts only. Credential
      // values remain solely in the process-local snapshot HMAC above.
      let nativeSource;
      if (!connection && selection.provider === 'deepseek-official'
          && typeof ref === 'string' && /^[A-Z_][A-Z0-9_]{0,127}$/.test(ref)) {
        let endpoint;
        try { endpoint = new URL(effective?.baseURL); } catch {}
        if (endpoint && ['http:', 'https:'].includes(endpoint.protocol)
            && !endpoint.username && !endpoint.password && !endpoint.search && !endpoint.hash) {
          const binding = {provider:'deepseek-official',protocol:'openai-chat',endpoint:(endpoint.origin+endpoint.pathname).replace(/\/+$/u,''),apiKeyEnv:ref};
          nativeSource = {source_ref:'product:deepseek-official',
            source_revision:'native-binding-v1:'+createHash('sha256').update(JSON.stringify(canonical(binding))).digest('hex'),
            kind:'product',provider:'deepseek-official',protocol:'openai-chat',scope:'product',configured:true,available:true,
            // Official versioned alias fact (2026-10-22 Models & Pricing). Do not
            // infer equivalence for proxy/custom channels or alter credentials.
            ...(endpoint.origin==='https://api.deepseek.com' && ['', '/v1'].includes(endpoint.pathname.replace(/\/+$/u,''))
              ? {model_aliases:{'deepseek-v4-flash':'deepseek-flash'}} : {})};
        }
      }
      const metadata = freeze({ ...selection, ...(nativeSource ? {native_source:nativeSource} : {}),...modelCapacity,model_capabilities:capabilities,native_installation:{...installationInfo,...fence.provenance(),transport}, ...(resolved.reasoningEffort === undefined ? {} : { reasoningEffort: resolved.reasoningEffort }),
        ...(sourceVersion === undefined ? {} : { source_version: sourceVersion }) });
      async function nativeRequest(body,callSignal){
        if(!nativeAdapter)throw new BridgeError(400,'UNSUPPORTED_NATIVE_ROUTE','The selected route has no verified native channel.');
        // JSON input is detached before the asynchronous attachment admission.
        const translated=translateNativeRequest(body,selection,requestedSelection?.id===undefined?[]:[requestedSelection.id]);
        if(translated.uploads.size&&!capabilities.input_modalities?.includes('image'))throw new BridgeError(403,'MODEL_INPUT_DISABLED','Selected model does not support images.');
        if(!attachmentStore&&translated.uploads.size){
          await ctx.plugin(attachmentsModule.LocalAttachmentStore,{dshHome:temporary,maxImageBytes:2*1024*1024,maxImagesPerMessage:8,maxMessageImageBytes:2*1024*1024});
          attachmentStore=ctx.get('attachments');
        }
        const canonicalRefs=new Map();
        for(const [id,upload]of translated.uploads){
          callSignal.throwIfAborted();
          if('sha256:'+createHash('sha256').update(upload.data).digest('hex')!==id)throw new BridgeError(400,'INVALID_IMAGE','Image digest does not match its reference.');
          const canonical=await attachmentStore.saveImage({data:upload.data,mediaType:upload.ref.mediaType,...upload.ref.name?{name:upload.ref.name}:{}});
          if(canonical.width!==upload.ref.width||canonical.height!==upload.ref.height)throw new BridgeError(400,'INVALID_IMAGE','Image dimensions do not match the uploaded raster.');
          canonicalRefs.set(id,canonical);
        }
        for(const message of translated.options.messages){
          for(const block of message.content)if(block.type==='image')block.attachment=canonicalRefs.get(block.attachment.attachmentId);
          if(message.role==='assistant'&&message.source.replayState!==undefined){
            const envelope=message.source.replayState,wrapped=envelope.response;
            if(!wrapped||wrapped.format!=='dsh-native-v1'||wrapped.provider!==selection.provider||wrapped.model!==selection.model||wrapped.source_version!==sourceVersion||!Object.hasOwn(wrapped,'state'))
              throw new BridgeError(409,'NATIVE_REPLAY_SOURCE_CHANGED','Native replay belongs to another frozen model source.');
            message.source={kind:'model',provider:selection.provider,model:selection.model,replayState:{response:wrapped.state,...envelope.blocks===undefined?{}:{blocks:envelope.blocks}}};
          }else if(message.role==='assistant'&&['platform','platform-native'].includes(message.source.provider)&&message.source.model==='default'){
            message.source={kind:'model',provider:selection.provider,model:selection.model};
          }
        }
        const projection=llm.projectToolUpdates(translated.options.messages,translated.options.tools,nativeModelInfo.toolUpdate,translated.options.toolHistory);
        translated.requestView={...translated.options,messages:projection.messages,tools:projection.tools};
        translated.contract.toolNames=(projection.tools??[]).map(t=>t.name);
        return translated;
      }
      return {
        metadata,
        supplier_request_contract: chatProvider ? 'single-fetch-v1' : undefined,
        streaming_contract: 'native-chunks-v1',
        async validateRequest(body,callSignal){
          const translated=await nativeRequest(body,callSignal);
          preparedNative={body,translated,digest:createHash('sha256').update(JSON.stringify(body)).digest('hex')};
        },
        async estimateRequest(body,callSignal){
          if(body.format!=='dsh-native-v1')return estimateRequestBudget(body,metadata,meter);
          const digest=createHash('sha256').update(JSON.stringify(body)).digest('hex');
          const translated=preparedNative?.digest===digest?preparedNative.translated:await nativeRequest(body,callSignal);
          preparedNative={body,translated,digest};
          const view=translated.requestView;
          const images=view.messages.flatMap(m=>m.content.filter(b=>b.type==='image'));
          const prices=nativeAdapter.imageRequestPricing(selection.provider,selection.model).priceImages(images);
          if(prices.length!==images.length)throw new BridgeError(409,'MODEL_BUDGET_UNAVAILABLE','Image price did not match request view.');
          const input=view.messages.reduce((sum,m)=>sum+meter.estimateMessage({...m,content:m.content.filter(b=>b.type!=='image')}),0)
            +meter.estimateToolsTokens({tools:view.tools})
            +(view.system?meter.estimateMessage({role:'system',content:[{type:'text',text:view.system}]}):0)
            +prices.reduce((sum,price)=>sum+price.visualTokens+meter.estimateContent([{type:'text',text:price.text}]),0);
          const output=translated.options.maxTokens??metadata.default_max_tokens;
          if(!Number.isSafeInteger(output)||output<1)throw new BridgeError(409,'MODEL_BUDGET_UNAVAILABLE','Output reservation is required.');
          return freeze({basis:'dsh-fixed-density-heuristic',input_tokens:input,output_reserve:output,total_tokens:input+output});
        },
        async complete(body, callSignal, {onChunk, withdrawnToolFeedback, managedPolicy=false} = {}) {
          if (onChunk !== undefined && typeof onChunk !== 'function') throw new TypeError('onChunk must be a trusted callback');
          if (disposed || used) throw new BridgeError(503, 'SNAPSHOT_CONSUMED', 'A model snapshot can dispatch only once.');
          used = true;
          callSignal.throwIfAborted();
          if(!managedPolicy && effective?.thinking==='disabled' && body.reasoning_effort!==undefined && body.reasoning_effort!=='off')throw new BridgeError(400,'UNSUPPORTED_REASONING_EFFORT','Thinking is disabled on the inherited adapter.');
          // 目录 id 只允许本次显式选择的那一个；别名与精确模型沿原规则。
          const native=body.format==='dsh-native-v1';
          const translated = native?(preparedNative?.digest===createHash('sha256').update(JSON.stringify(body)).digest('hex')?preparedNative.translated:await nativeRequest(body,callSignal)):translateRequest(body, selection, requestedSelection?.id === undefined ? [] : [requestedSelection.id], {withdrawnToolFeedback});
          if(native){chatRegistration?.();ctx.llm.registerAdapter([selection.provider],nativeAdapter);}
          else if(chatProvider)chatProvider.bind(body,translated);
          else if(Object.keys(translated.extensions).length)throw new BridgeError(400,'UNSUPPORTED_OPTION','The selected provider does not support these native extensions.');
          const assembler = new llm.BlockAssembler();
          let finish, nativeFinish, bytes = 0;
          // Exactly one native stream, no Agent, no session, no tool execution/retry.
          const options = Object.freeze({ ...translated.options, signal: callSignal });
          for await (const chunk of ctx.llm.stream(options)) {
            callSignal.throwIfAborted();
            bytes += Buffer.byteLength(JSON.stringify(chunk));
            if (bytes > 16 * 1024 * 1024) throw new BridgeError(502, 'OUTPUT_TOO_LARGE', 'Native model output exceeded the bridge limit.');
            assembler.push(chunk);
            let outputChunk=chunk;
            if(native&&chunk.type==='finish'){
              outputChunk={...chunk,...chunk.replayState===undefined?{}:{replayState:{...chunk.replayState,response:{format:'dsh-native-v1',provider:selection.provider,model:selection.model,source_version:sourceVersion,state:chunk.replayState.response}}}};
              nativeFinish=outputChunk;
            }
            if(onChunk)await deliver(onChunk,outputChunk,callSignal);
            if (chunk.type === 'finish') { finish = chunk.reason; break; }
          }
          if(chatProvider?.failure)throw chatProvider.failure;
          if (!finish) throw new BridgeError(502, 'INCOMPLETE_STREAM', 'Native model stream ended without a terminal event.');
          if (['error', 'aborted'].includes(finish.kind)) throw upstreamError(finish.failure?.code);
          return { ...completion(selection, assembler.blocks(), finish, assembler.usage, translated.contract),
            ...(native?{native_finish:nativeFinish}:{}),
            ...(sourceVersion === undefined ? {} : { model_snapshot: { provider: selection.provider, model: selection.model, native_source_version: sourceVersion } }) };
        },
        close,
      };
    } catch (e) { await close(); throw e; }
  }
  return { snapshot, requiresTenantConnection, estimateRequest:(body,metadata)=>estimateRequestBudget(body,metadata,meter), installation:installationInfo, async close() { stopped = true; try{await Promise.allSettled([...contexts].map(close => close()));}finally{fence.dispose();} } };
  }catch(error){fence.dispose();throw error;}
}
