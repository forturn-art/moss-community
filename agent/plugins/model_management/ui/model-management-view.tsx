import {useModelCopy, type ModelCopy} from './model-copy'
import {PageActions} from './page-actions'
import {useEffect,useLayoutEffect,useRef,useState} from 'react'
import {accountForRequest} from './request'
import {AssetModal,ErrorBanner} from '@dsh/ui-dom/react'
import {centralTenantEndpoint,ModelRoutingReceipt,modelErrorMessage,useModelRequestScope,withTimeout,type ConfigEditState} from './conversation-runtime-config'

type Request=(url:string,init?:RequestInit)=>Promise<unknown>
type Reporter=(value:ConfigEditState)=>void
export type ModelPolicy={connection_id:string;source_ref?:string;source_revision?:string;tenant_enabled:boolean;allow_text:boolean;allow_images:boolean;context_budget:number|null;max_output:number|null;reasoning_effort:string;managed:boolean}
type Capability={verified?:boolean;source?:string;context_window?:number;max_output_tokens?:number;adapter_default_output_guard?:number;input_modalities?:string[];reasoning_efforts?:string[]}
type Model={id:string;model:string;provider:string;connection_id?:string;display_name?:string;description?:string;enabled?:boolean;capabilities?:string[];capability_metadata?:Capability}
type ModelDirectory = {revision: number; items: Model[]}
type NativeSource={source_ref:string;source_revision:string;kind:string;provider:string;protocol:string;scope:string;available:boolean;configured:boolean;models:string[];capabilities:Record<string,Capability>}
type Settings={effective?:string;default_model_id?:string|null;main?:{model?:string};model_aliases?:Record<string,{canonical_id:string;source_ref:string;source_revision:string;version:number}>;native_sources?:Record<string,NativeSource>;key_state?:{tenant_configured:boolean;source:string;masked:string;count:number;default_available?:boolean|null|'unknown'};connection?:{api_base?:string};model_verification_supported?:boolean;configuration_scope?:string;smart_routing?:boolean;catalog:Model[];catalog_revision:number;connection_revision:number;policy_revision:number;selected:string;model_policies:Record<string,ModelPolicy>;chat_models?:Record<string,string>;plugin_model?:string;selection_mode?:string;purposes?:Record<string,string>;providers?:{id:string;label:string;capabilities:string[]}[]}
type Transport={profile:'standard'|'gateway-v1';auth:'bearer'|'raw';host:string;allow_private_http:boolean;thinking:'inherit'|'omit'|'enabled'|'disabled'}
const transportDefaults=(value?:Transport):Transport=>({profile:'standard',auth:'bearer',host:'',allow_private_http:false,thinking:'inherit',...value})
type Connection={id:string;provider:string;name:string;api_base:string;capabilities:string[];transport?:Transport;configured?:boolean;masked_key?:string;key_added_by?:string|null;key_added_at?:string|null;model_ids?:string[]}
type Connections={revision:number;items:Connection[];providers?:{id:string;name:string}[]}
const endpoint='/api/v1/settings/model'
const canonical=(value:unknown):unknown=>Array.isArray(value)?value.map(canonical):value&&typeof value==='object'?Object.fromEntries(Object.entries(value).sort(([a],[b])=>a.localeCompare(b)).map(([key,item])=>[key,canonical(item)])):value
const signature=(value:unknown)=>JSON.stringify(canonical(value))
const nameOf=(model:Model)=>model.display_name||model.model||model.id
export const tokenLabel=(value:number)=>value%1000000===0?`${value/1000000}M`:value%1048576===0?`${value/1048576}M`:value%1024===0?`${value/1024}K`:value%1000===0?`${value/1000}K`:value.toLocaleString('zh-CN')
const limits=[1024,2048,4096,8192,16384,32768,65536,131072,196608,262144,524288,1048576,2097152]
function budgetOptions(max:number|undefined,current:number|null){return [...new Set([...limits.filter(value=>max!==undefined&&value<=max),...(max?[max]:[]),...(current?[current]:[])])].sort((a,b)=>a-b)}
const credentialText=(connection:Connection|undefined,copy:ModelCopy)=>connection?.configured?copy("已保存 · {{key}}", {key:connection.masked_key||'••••••••'}):copy("尚未配置凭据")
const date=(value?:string|null)=>value?new Date(value).toLocaleString('zh-CN'):'未记录'
const defaultPolicy=(model:Model):ModelPolicy=>({connection_id:model.connection_id||'',tenant_enabled:true,allow_text:true,allow_images:false,context_budget:null,max_output:null,reasoning_effort:'auto',managed:true})

export function nativeSourceFor(model:Model,data:Settings):NativeSource|undefined{
 const policy=data.model_policies?.[model.id],ref=policy?.source_ref
 if(policy?.connection_id||(!ref&&model.connection_id)||(!ref&&(data.key_state?.tenant_configured||data.connection?.api_base)))return undefined
 const sources=ref?[data.native_sources?.[ref]]:Object.values(data.native_sources||{})
 const matches=sources.filter((source):source is NativeSource=>!!source&&(!ref||source.source_ref===ref)&&source.kind==='product'&&source.available===true&&source.configured===true&&source.provider===model.provider&&typeof source.source_ref==='string'&&!!source.source_ref&&typeof source.source_revision==='string'&&!!source.source_revision&&Array.isArray(source.models)&&source.models.includes(model.model))
 return matches.length===1?matches[0]:undefined
}
export function nativeDraftConflict(data:Settings,drafts:Record<string,ModelPolicy>):boolean{return Object.entries(drafts).some(([id,policy])=>{if(!policy.source_ref)return false;const model=data.catalog.find(item=>item.id===id),source=model?nativeSourceFor(model,data):undefined;return !source||source.source_ref!==policy.source_ref||source.source_revision!==policy.source_revision})}
export const modelCapability=(model:Model,source?:NativeSource):Capability|undefined=>source?source.capabilities?.[model.model]:model.capability_metadata
export const nativePolicy=(policy:ModelPolicy,source:NativeSource):ModelPolicy=>({...policy,connection_id:'',source_ref:source.source_ref,source_revision:source.source_revision,managed:true})

function useReport(dirty:boolean,busy:boolean,report?:Reporter){useEffect(()=>{report?.({dirty,busy});return()=>report?.({dirty:false,busy:false})},[dirty,busy,report])}

/** Alias old IDs are hidden from the card list but must stay in the saved catalog. */
export function modelHiddenIds(data:Settings):Set<string>{
 const hidden=new Set<string>(),bindings=data.model_aliases||{}
 for(const [oldId,binding] of Object.entries(bindings)){
  const old=data.catalog.find(item=>item.id===oldId),current=data.catalog.find(item=>item.id===binding?.canonical_id)
  if(!old||!current||old.id===current.id||old.provider!==current.provider||binding.version!==1||!binding.source_ref||!binding.source_revision||bindings[current.id])continue
  hidden.add(oldId)
 }
 return hidden
}
export function modelCardProjection(data:Settings){
 const hidden=modelHiddenIds(data),aliases:Record<string,string[]>={},bindings=data.model_aliases||{}
 for(const [oldId,binding] of Object.entries(bindings)){
  if(!hidden.has(oldId))continue
  const old=data.catalog.find(item=>item.id===oldId)!,current=data.catalog.find(item=>item.id===binding?.canonical_id)!
  ;(aliases[current.id]??=[]).push(old.model)
 }
 return {models:data.catalog.filter(item=>!hidden.has(item.id)),selected:hidden.has(data.selected)?bindings[data.selected].canonical_id:data.selected,aliases}
}
/** Reorder sortable slots only; alias/non-chat rows keep their exact catalog slots. */
export function reorderCatalog<T extends {id:string}>(items:T[],orderedIds:string[],fixed:Set<string>):T[]{
 const byId=new Map(items.map(item=>[item.id,item]))
 const visibleSlots=items.filter(item=>!fixed.has(item.id))
 const allowed=new Set(visibleSlots.map(item=>item.id))
 const ordered=orderedIds.filter(id=>allowed.has(id)).map(id=>byId.get(id)!)
 if(ordered.length!==visibleSlots.length||new Set(ordered.map(item=>item.id)).size!==ordered.length)return items
 const result=[...items];let index=0
 for(let i=0;i<result.length;i++)if(!fixed.has(result[i].id))result[i]=ordered[index++]
 return result
}

type ModelDialog={scope:object;id:string;kind:'new'|'model'|'connection'|'batch'|'source'|'test'}
type VerifyResult={
 ok?:boolean; status:string; response_received?:boolean; error?:string|null; elapsed_ms?:number|null
 model_routing?:Parameters<typeof ModelRoutingReceipt>[0]['routing'] & {provider?:string}
 usage?:{input_tokens?:number|null;output_tokens?:number|null;prompt_tokens?:number|null;completion_tokens?:number|null;total_tokens?:number|null}|null
}
const emptyEdit:ConfigEditState={dirty:false,busy:false}
const isChat=(model:Model)=>!model.capabilities||model.capabilities.includes('chat')
const providerLabel=(model:Model,data:Settings)=>data.providers?.find(item=>item.id===model.provider)?.label||model.provider
const policyFor=(model:Model,data:Settings):ModelPolicy=>({...defaultPolicy(model),...data.model_policies?.[model.id]})
const isEnabled=(model:Model,policy:ModelPolicy)=>model.enabled!==false&&policy.tenant_enabled
const connectionFor=(policy:ModelPolicy,connections:Connections)=>connections.items.find(item=>item.id===policy.connection_id)

function verificationBlock(model:Model,data:Settings,connections:Connections,copy:ModelCopy){
 const policy=policyFor(model,data),cap=modelCapability(model,nativeSourceFor(model,data))
 if(!isEnabled(model,policy))return copy("该型号已停用。启用并保存后可测试。")
 if(data.model_verification_supported===false)return copy("当前服务尚未接通单型号测试。")
 if(!policy.allow_text)return copy("该型号未允许文字输入。启用文字并保存后可测试。")
 if(cap?.verified===true&&cap.input_modalities?.length&&!cap.input_modalities.includes('text'))return copy("当前接入不支持文字测试。")
 if(policy.source_ref&&!nativeSourceFor(model,data))return copy("原生来源暂不可用或未获授权。")
 if(connectionFor(policy,connections)?.configured===false)return copy("当前租户连接尚未配置凭据。")
 return ''
}

function VerifyReceipt({model,result}:{model:Model;result:VerifyResult}){
 const copy = useModelCopy()
 const routing=result.model_routing
 const received=result.ok===true&&result.status==='ok'&&result.response_received===true
 const confirmed=routing?.runtime_confirmed===true
 const expected=routing?.requested_model===model.id&&routing.resolved_model===model.model&&(!routing.provider||routing.provider===model.provider)
 const passed=received&&confirmed&&expected
 const status=passed?copy("测试通过"):!received?copy("测试失败"):!confirmed?copy("实际采用未确认"):copy("实际采用与请求型号不一致")
 const tokens=(value?:number|null)=>typeof value==='number'&&Number.isFinite(value)&&value>=0?value.toLocaleString('zh-CN'):copy("未记录")
 const usage=result.usage
 const rateLimited=result.error==='upstream_http_429'||result.error==='429'
 return <>
  <p role="status" className={passed?'model-ready':'model-test-warning'}><strong>{status}</strong></p>
  {!received&&result.error&&<p className="model-test-warning">{rateLimited?copy("供应商限流（429）"):modelErrorMessage(result.error)}</p>}
  <dl className="model-dialog-facts">
   <dt>{copy("请求型号")}</dt><dd>{model.model}</dd>
   <dt>{copy("实际采用")}</dt><dd>{confirmed&&routing?.resolved_model?routing.resolved_model:copy("未确认")}</dd>
   <dt>{copy("供应商回报")}</dt><dd>{routing?.provider_reported_model||copy("未回报")}</dd>
   <dt>{copy("响应耗时")}</dt><dd>{typeof result.elapsed_ms==='number'&&Number.isFinite(result.elapsed_ms)?copy("{{latency}} 毫秒", {latency: result.elapsed_ms.toLocaleString('zh-CN')}):copy("未记录")}</dd>
   <dt>{copy("用量")}</dt><dd>{usage?copy("输入 {{input}} · 输出 {{output}} Token", {input: tokens(usage.input_tokens??usage.prompt_tokens), output: tokens(usage.output_tokens??usage.completion_tokens)}):copy("未记录")}</dd>
   {typeof usage?.total_tokens==='number'&&<><dt>{copy("总用量")}</dt><dd>{tokens(usage.total_tokens)} Token</dd></>}
  </dl>
  <details><summary tabIndex={0}>{copy("技术回执")}</summary>
   <p className="muted">{copy("状态 ")}{result.status}{result.error?` · ${result.error}`:''}</p>
   <ModelRoutingReceipt routing={routing} elapsedMs={result.elapsed_ms??undefined}/>
  </details>
 </>
}

function ModelSourceDetails({model,data,connections,aliases}:{model:Model;data:Settings;connections:Connections;aliases?:string[]}){
 const copy = useModelCopy()
 const policy=policyFor(model,data),native=nativeSourceFor(model,data),connection=connectionFor(policy,connections)
 const legacy=model.provider==='deepseek-official'&&!policy.source_ref&&!connection&&!data.model_policies?.[model.id]?.managed
 const tenantOverride=legacy&&(data.key_state?.tenant_configured||data.connection?.api_base)
 return <dl className="model-dialog-facts">
  <dt>{copy("准确型号")}</dt><dd>{model.model}</dd>
  <dt>{copy("供应商")}</dt><dd>{providerLabel(model,data)}</dd>
  <dt>{copy("配置来源")}</dt><dd>{native?copy("平台原生运行域"):connection?copy("当前租户连接"):policy.source_ref?copy("原生来源暂不可用或未获授权"):tenantOverride?copy("来自原租户配置，尚未接管"):legacy?copy("来自底座，尚未接管"):copy("连接来源未确认")}</dd>
  {native&&<><dt>{copy("来源引用")}</dt><dd>{native.source_ref}</dd><dt>{copy("协议")}</dt><dd>{native.protocol}</dd><dt>{copy("范围")}</dt><dd>{native.scope}</dd><dt>{copy("来源修订")}</dt><dd>{native.source_revision}</dd><dt>{copy("凭据")}</dt><dd>{copy("由原生运行域管理")}</dd></>}
  {connection&&<><dt>{copy("连接")}</dt><dd>{connection.name||connection.id}</dd><dt>{copy("凭据")}</dt><dd>{credentialText(connection,copy)}</dd><dt>{copy("添加人")}</dt><dd>{connection.key_added_by||copy("未记录")}</dd><dt>{copy("添加时间")}</dt><dd>{date(connection.key_added_at)}</dd></>}
  {legacy&&<><dt>{copy("可用性")}</dt><dd>{tenantOverride?(data.key_state?.tenant_configured?copy("原租户凭据已保存"):copy("连接覆盖不完整")):data.key_state?.default_available===false?copy("连接不可用"):copy("待实际调用核验")}</dd></>}
  {!!aliases?.length&&<><dt>{copy("兼容旧型号")}</dt><dd>{aliases.join('、')}</dd></>}
 </dl>
}

function ModelPolicyEditor({model,data,connections,policy,dirty,busy,conflict,isDefault,nameDirty,onChange,onRevert,onSave,onDefault,onClose}:{
 model:Model;data:Settings;connections:Connections;policy:ModelPolicy;dirty:boolean;busy:boolean;conflict:boolean;isDefault:boolean;nameDirty:boolean
 onChange:(change:Partial<ModelPolicy>)=>void;onRevert:()=>void;onSave:()=>void;onDefault:()=>void;onClose:()=>void
}){
 const copy = useModelCopy()
 const label=nameOf(model),native=nativeSourceFor(model,data),connection=connectionFor(policy,connections)
 const cap=modelCapability(model,native),verified=cap?.verified===true,outputGuard=cap?.max_output_tokens??cap?.adapter_default_output_guard
 const imageSupported=verified&&cap.input_modalities?.includes('image')===true
 const reasoning=verified?cap.reasoning_efforts||[]:[]
 const policySupported=typeof data.policy_revision==='number'&&typeof data.connection_revision==='number'
 const invalid=(!policy.allow_text&&!policy.allow_images)||policy.allow_images&&!imageSupported||
  policy.context_budget!==null&&(!verified||!cap.context_window||policy.context_budget>cap.context_window)||
  policy.max_output!==null&&(!verified||!outputGuard||policy.max_output>outputGuard)||
  policy.max_output!==null&&policy.context_budget!==null&&policy.max_output>=policy.context_budget
 return <>
  {!policySupported&&<p role="status">{copy("当前服务尚未提供逐模型策略版本，参数编辑暂不可用。")}</p>}
  {!connection&&!native&&<p className="muted">{policy.source_ref?copy("原生来源暂不可用或未获授权，参数暂不可修改。"):copy("来源尚未确认。可在连接设置中关联本单位连接。")}</p>}
  {conflict&&<p role="alert">{copy("配置或来源版本已变化，旧参数草稿保留。请关闭并刷新后再编辑。")}</p>}
  <fieldset aria-label={copy("模型参数")} className="model-entry-grid model-parameter-fields" disabled={busy||!policySupported||(!connection&&!native)}>
   <span className="model-policy-switch">{copy("启用状态")}<label className="switch"><input type="checkbox" aria-label={copy("启用{{name}}", {name: label})} checked={policy.tenant_enabled} disabled={model.enabled===false} onChange={event=>onChange({tenant_enabled:event.target.checked})}/><span/></label></span>
   <span className="model-policy-switch">{copy("文字输入")}<label className="switch"><input type="checkbox" aria-label={copy("{{name}}允许文字", {name: label})} checked={policy.allow_text} onChange={event=>onChange({allow_text:event.target.checked})}/><span/></label></span>
   <div className="model-policy-field">
    <span className="model-policy-switch">{copy("图片输入")}<label className="switch"><input type="checkbox" aria-label={copy("{{name}}允许图片", {name: label})} checked={policy.allow_images} disabled={!imageSupported} onChange={event=>onChange({allow_images:event.target.checked})}/><span/></label></span>
    <small>{!verified?copy("能力待核对"):imageSupported?copy("图片许可需经实际调用验证"):cap.input_modalities?.includes('text')?copy("当前接入仅支持文字"):copy("当前接入未确认支持图片")}</small>
   </div>
   <div className="model-policy-field">
    <span className="model-policy-switch">{copy("推理")}{reasoning.includes('off')&&<label className="switch"><input type="checkbox" aria-label={copy("{{name}}开启推理", {name: label})} checked={policy.reasoning_effort!=='off'} onChange={event=>onChange({reasoning_effort:event.target.checked?'auto':'off'})}/><span/></label>}
    </span>
    <select className="cfg-select" aria-label={copy("{{name}}推理强度", {name: label})} disabled={!reasoning.length||policy.reasoning_effort==='off'} value={policy.reasoning_effort} onChange={event=>onChange({reasoning_effort:event.target.value})}>
     <option value="auto">{copy("沿用原生")}</option>
     {reasoning.filter(value=>value!=='auto').map(value=><option key={value} value={value}>{({off:copy("关闭"),minimal:copy("最低"),low:copy("低"),medium:copy("中"),high:copy("高"),xhigh:copy("更高"),max:copy("最高")} as Record<string,string>)[value]||value}</option>)}
    </select>
    <small>{reasoning.length?(policy.reasoning_effort==='auto'?copy("沿用底座；以实际回执为准"):copy("按型号支持的强度")):copy("推理能力待核对")}</small>
   </div>
   {([['context_budget',copy("上下文"),verified?cap.context_window:undefined],['max_output',copy("最大输出"),verified?outputGuard:undefined]] as const).map(([key,title,max])=><label className="model-policy-field" key={key}>{title}
    <select className="cfg-select" aria-label={`${label}${title}`} value={policy[key]??''} onChange={event=>onChange({[key]:event.target.value===''?null:Number(event.target.value)})}>
     <option value="">{copy("沿用原生")}{!max?copy("（待核对）"):''}</option>
     {budgetOptions(max,policy[key]).map(value=><option value={value} key={value}>{tokenLabel(value)}</option>)}
    </select>
    <small>{max?`${key==='max_output'&&!cap?.max_output_tokens?copy("原生默认保护上限"):copy("上限")} ${tokenLabel(max)} Token`:copy("容量待核对")}</small>
   </label>)}
  </fieldset>
  <details><summary tabIndex={0}>{copy("型号与来源")}</summary><ModelSourceDetails model={model} data={data} connections={connections}/></details>
  {dirty&&invalid&&<p role="status">{copy("请核对输入许可和预算范围。")}</p>}
  <div className="model-entry-actions">
   {!isDefault&&<button type="button" className="btn" disabled={busy||dirty||nameDirty||conflict||!isEnabled(model,policy)||!policy.allow_text} onClick={onDefault}>{copy("设为默认")}</button>}
   {dirty&&<button type="button" className="btn" disabled={busy} onClick={onRevert}>{copy("恢复参数")}</button>}
   <button type="button" className="btn" disabled={busy} onClick={onClose}>{copy("取消")}</button>
   <button type="button" className="btn primary" disabled={busy||!dirty||nameDirty||invalid||conflict} onClick={onSave}>{copy("保存模型参数")}</button>
  </div>
 </>
}

async function readCurrentDirectory(request:Request,revision:number){
 const directory=await withTimeout(request(endpoint+'/catalog')) as ModelDirectory
 if(!Array.isArray(directory?.items)||!Number.isSafeInteger(directory.revision))throw Error('模型目录读回不完整。')
 if(directory.revision!==revision)throw Error('revision_conflict')
 return directory
}

export function ModelCardsPanel({request,onEditState,actionTarget,active=true,onOpenRouting}:{
 request:Request;onEditState?:Reporter;actionTarget?:HTMLElement|null;active?:boolean;onOpenRouting?:()=>void
}){
 const copy = useModelCopy()
 const lifetime=useModelRequestScope(request)
 const platformAdmin=accountForRequest(request)?.permissions?.includes('platform:admin')===true
 const [stored,setStored]=useState<{scope:object;data:Settings;connections:Connections}|null>(null)
 const [status,setStatus]=useState({busy:false,error:'',notice:''})
 const [opened,setOpened]=useState<ModelDialog|null>(null)
 const [editSection,setEditSection]=useState<'policy'|'connection'>('policy')
 const [policyBlocked,setPolicyBlocked]=useState(false)
 const [policyDraft,setPolicyDraft]=useState<{scope:object;modelId:string;value:ModelPolicy;revision:number}|null>(null)
 const [nameDraft,setNameDraft]=useState<string|null>(null)
 const [entryEdit,setEntryEdit]=useState<ConfigEditState>(emptyEdit)
 const entryReport=useRef<Reporter>(setEntryEdit).current
 const [discard,setDiscard]=useState(false)
 const [sectionWarning,setSectionWarning]=useState(false)
 const [orderDraft,setOrderDraft]=useState<{scope:object;ids:string[];revision:number}|null>(null)
 const [tests,setTests]=useState<{scope:object;items:Record<string,VerifyResult>}|null>(null)
 const testController=useRef<AbortController|null>(null)
 const [testing,setTesting]=useState(false)
 const [saving,setSaving]=useState(false)
 const sortButton=useRef<HTMLButtonElement>(null)
 const modelList=useRef<HTMLDivElement>(null)
 const continueEdit=useRef<HTMLButtonElement>(null)
 const dialogTrigger=useRef<HTMLElement|null>(null)
 const dialogBody=useRef<HTMLDivElement>(null)
 const data=stored?.scope===lifetime.scope?stored.data:null
 const connections=stored?.scope===lifetime.scope?stored.connections:null
 const projection=data?modelCardProjection(data):null
 const models=projection?.models.filter(isChat)??[]
 const sorting=orderDraft?.scope===lifetime.scope?orderDraft:null
 const dialog=opened?.scope===lifetime.scope?opened:null
 const activeModel=models.find(item=>item.id===dialog?.id)
 const draft=policyDraft?.scope===lifetime.scope&&activeModel?.id===policyDraft.modelId?policyDraft:null
 const savedPolicy=data&&activeModel?policyFor(activeModel,data):null
 const connectionList=connections?.items.filter(item=>item.capabilities?.includes('chat'))??[]
 const ordered=sorting?sorting.ids.flatMap(id=>models.filter(model=>model.id===id)):models
 const currentResult=dialog?.kind==='test'&&tests?.scope===lifetime.scope?tests.items[dialog.id]:undefined
 const orderDirty=!!sorting&&signature(sorting.ids)!==signature(models.map(model=>model.id))
 const nameDirty=!!activeModel&&nameDraft!==null&&nameDraft.trim()!==nameOf(activeModel)
 const dirty=!!draft||nameDirty||entryEdit.dirty
 const busy=status.busy||entryEdit.busy
 const conflict=policyBlocked||!!draft&&!!data&&(draft.revision!==data.policy_revision||nativeDraftConflict(data,{[draft.modelId]:draft.value}))
 useReport(dirty||orderDirty||saving,busy,onEditState)
 useEffect(()=>{if(discard)continueEdit.current?.focus()},[discard])
 useEffect(()=>()=>{testController.current?.abort();testController.current=null},[lifetime.scope])

 const update=(patch:Partial<typeof status>)=>{
  if(lifetime.current())setStatus(previous=>({...previous,...patch}))
 }
 const load=async()=>{
  const task=lifetime.begin()
  update({busy:true,error:'',notice:''})
  try{
   const [settings,linked]=await Promise.all([withTimeout(task.request(endpoint)),withTimeout(task.request(endpoint+'/connections'))]) as [Settings,Connections]
   if(!Array.isArray(settings.catalog)||!Array.isArray(linked.items))throw Error(copy("模型配置回执不完整"))
   if(task.current())setStored({scope:lifetime.scope,data:settings,connections:linked})
  }catch(error){if(task.current())update({error:modelErrorMessage(error)})}
  finally{if(task.current())update({busy:false})}
 }
 useEffect(()=>{void load()},[lifetime.scope])

 const endDialog=()=>{
  const trigger=dialogTrigger.current
  dialogTrigger.current=null
  requestAnimationFrame(()=>{if(trigger?.isConnected)trigger.focus()})
  testController.current?.abort();testController.current=null
  setTesting(false);setOpened(null);setPolicyDraft(null);setNameDraft(null);setPolicyBlocked(false);setDiscard(false);setSectionWarning(false)
  update({error:''})
 }
 const closeDialog=()=>{
  if(busy)return
  if(dirty){setDiscard(true);return}
  endDialog()
 }
 const open=(kind:ModelDialog['kind'],id='')=>{
  if(!lifetime.current()||busy||sorting)return
  dialogTrigger.current=document.activeElement instanceof HTMLElement?document.activeElement:null
  setEditSection(kind==='connection'?'connection':'policy')
  setOpened({scope:lifetime.scope,kind,id})
  update({error:'',notice:''})
 }
 const change=(patch:Partial<ModelPolicy>)=>{
  if(!lifetime.current()||busy||!data||!connections||!activeModel||!savedPolicy)return
  const native=nativeSourceFor(activeModel,data)
  const value={...(draft?.value??savedPolicy),...patch,managed:true}
  if(!native&&!connectionFor(value,connections))return
  const before=native?nativePolicy(savedPolicy,native):{...savedPolicy,managed:true}
  const after=native?nativePolicy(value,native):value
  setPolicyDraft(signature(before)===signature(after)?null:{
   scope:lifetime.scope,modelId:activeModel.id,value:after,revision:draft?.revision??data.policy_revision,
  })
  setDiscard(false);setSectionWarning(false);update({error:''})
 }
 const persist=async(makeDefault=false)=>{
  if(!lifetime.current()||!data||!activeModel||busy||nameDirty||conflict||(!draft&&!makeDefault))return
  const model=activeModel,policy=draft?.value,task=lifetime.begin()
  let submitted=false
  setSaving(true);update({busy:true,error:'',notice:''})
  try{
   // Alias entries are compatibility references. Write the canonical policy only.
   const hidden=modelHiddenIds(data)
   const activePolicies=Object.fromEntries(Object.entries(data.model_policies||{}).filter(([id])=>!hidden.has(id)))
   const body={expected_revision:data.catalog_revision,expected_policy_revision:data.policy_revision,expected_connection_revision:data.connection_revision,
    ...(policy?{model_policies:{...activePolicies,[model.id]:policy}}:{}),...(makeDefault?{model:model.id}:{})}
   await task.request(endpoint,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
   submitted=true
   const value=await withTimeout(task.request(endpoint)) as Settings
   if((policy&&signature(value.model_policies?.[model.id])!==signature(policy))||(makeDefault&&value.selected!==model.id))
    throw Error(copy("保存已提交，但读回与草稿不一致；请核对，草稿保留，不自动重发。"))
   if(task.current()){
    setStored(previous=>previous?.scope===lifetime.scope?{...previous,data:value}:previous)
    endDialog()
    update({notice:copy("已保存并读回，下一轮采用；真实运行待核验。")})
   }
  }catch(error){
   if(task.current()){
    const message=modelErrorMessage(error)
    if(submitted||/revision_conflict|model_source_unavailable/.test(String(error)))setPolicyBlocked(true)
    update({error:message})
   }
  }
  finally{if(task.current()){setSaving(false);update({busy:false})}}
 }
 const verify=async(model:Model)=>{
  if(testController.current||!data||!connections||!lifetime.current()||verificationBlock(model,data,connections,copy))return
  const controller=new AbortController(),task=lifetime.begin()
  testController.current=controller;setTesting(true)
  const record=(result:VerifyResult)=>{
   if(controller.signal.aborted||testController.current!==controller||!task.current())return
   setTests(previous=>({scope:lifetime.scope,items:{...(previous?.scope===lifetime.scope?previous.items:{}),[model.id]:result}}))
  }
  try{
   const result=await task.request(endpoint+'/verify',{method:'POST',headers:{'Content-Type':'application/json'},
    signal:controller.signal,body:JSON.stringify({requested_model:model.id})}) as VerifyResult
   record(result)
  }catch(error){
   const failure=error as {httpStatus?:number;status?:number;code?:string}
   const code=failure.httpStatus===429||failure.status===429?'upstream_http_429':failure.code||modelErrorMessage(error)
   record({status:'failed',error:code})
  }finally{
   if(testController.current===controller){testController.current=null;if(task.current())setTesting(false)}
  }
 }
 const openTest=(model:Model)=>{
  if(busy||sorting||dialog)return
  open('test',model.id)
  if(!tests||tests.scope!==lifetime.scope||!tests.items[model.id])void verify(model)
 }
 const startOrder=()=>{
  if(!platformAdmin||!data||busy||!lifetime.current())return
  setOrderDraft({scope:lifetime.scope,ids:models.map(model=>model.id),revision:data.catalog_revision})
  update({error:'',notice:copy("调整列表顺序，保存后前台对话采用同一顺序。")})
  requestAnimationFrame(()=>modelList.current?.querySelector<HTMLButtonElement>('.model-card-order button:not(:disabled)')?.focus())
 }
 const moveCard=(id:string,direction:-1|1,currentTarget:HTMLElement)=>{
  if(!sorting||!platformAdmin||!lifetime.current()||busy)return
  const from=sorting.ids.indexOf(id),to=from+direction
  if(from<0||to<0||to>=sorting.ids.length)return
  const ids=[...sorting.ids];[ids[from],ids[to]]=[ids[to],ids[from]]
  setOrderDraft({...sorting,ids})
  const controls=currentTarget.parentElement
  requestAnimationFrame(()=>{if(currentTarget.matches(':disabled'))controls?.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus()})
 }
 const cancelOrder=()=>{
  setOrderDraft(null);update({error:'',notice:copy("已取消调整。")})
  requestAnimationFrame(()=>sortButton.current?.focus())
 }
 const saveName=async()=>{
  const displayName=nameDraft?.trim()
  if(!platformAdmin||!lifetime.current()||!data||!activeModel||!showPolicy||
   busy||!nameDirty||!displayName||[...displayName].length>80)return
  const modelId=activeModel.id,task=lifetime.begin(),url=endpoint+'/catalog'
  setSaving(true);update({busy:true,error:'',notice:''})
  try{
   const directory=await readCurrentDirectory(task.request,data.catalog_revision)
   if(!directory.items.some(item=>item.id===modelId))throw Error('revision_conflict')
   const items=directory.items.map(item=>item.id===modelId?{...item,display_name:displayName}:item)
   await task.request(url,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({items,expected_revision:directory.revision})})
   const value=await withTimeout(task.request(endpoint)) as Settings
   if(value.catalog.find(item=>item.id===modelId)?.display_name!==displayName)
    throw Error(copy("名称已提交，但读回未确认。请关闭弹窗并刷新后核对。"))
   if(task.current()){
    setStored(previous=>previous?.scope===lifetime.scope?{...previous,data:value}:previous)
    setNameDraft(null);setDiscard(false);setSectionWarning(false);update({notice:copy("显示名称已保存并读回。")})
   }
  }catch(error){if(task.current())update({error:String(error).includes('revision_conflict')?copy("模型目录已变化。请关闭弹窗并刷新后重新改名。"):modelErrorMessage(error)})}
  finally{if(task.current()){setSaving(false);update({busy:false})}}
 }
 const saveOrder=async()=>{
  if(!platformAdmin||!data||!lifetime.current()||busy||!sorting||!orderDirty)return
  const staleOrder=copy("模型目录版本已变化。请取消本次调整，刷新后重新排序。")
  if(sorting.revision!==data.catalog_revision){update({error:staleOrder});return}
  const hidden=modelHiddenIds(data),task=lifetime.begin(),url=endpoint+'/catalog'
  setSaving(true);update({busy:true,error:'',notice:''})
  try{
   // Settings adds display-only flags. Round-trip the original directory.
   const catalog=await readCurrentDirectory(task.request,sorting.revision)
   if(!task.current())return
   const fixed=new Set(catalog.items.filter(item=>hidden.has(item.id)||!isChat(item)).map(item=>item.id))
   const items=reorderCatalog(catalog.items,sorting.ids,fixed)
   if(items===catalog.items)throw Error('revision_conflict')
   await task.request(url,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({items,expected_revision:catalog.revision})})
   const value=await withTimeout(task.request(endpoint)) as Settings
   if(signature(value.catalog.map(item=>item.id))!==signature(items.map(item=>item.id)))throw Error(copy("排序已提交，但目录读回顺序不一致；请刷新核对，不自动重发。"))
   if(task.current()){
    setStored(previous=>previous?.scope===lifetime.scope?{...previous,data:value}:previous)
    setOrderDraft(null);update({notice:copy("模型顺序已保存并读回；前台对话按同一目录顺序显示。")})
    requestAnimationFrame(()=>sortButton.current?.focus())
   }
  }catch(error){if(task.current())update({error:String(error).includes('revision_conflict')?staleOrder:modelErrorMessage(error)})}
  finally{if(task.current()){setSaving(false);update({busy:false})}}
 }

 const dialogTitle=dialog&&({new:copy("添加模型"),model:copy("编辑模型"),connection:copy("连接设置"),batch:copy("管理型号"),source:copy("模型来源"),test:copy("测试模型")})[dialog.kind]
 const native=data&&activeModel&&nativeSourceFor(activeModel,data)
 const testBlock=data&&connections&&activeModel&&dialog?.kind==='test'?verificationBlock(activeModel,data,connections,copy):''
 const editModel=dialog?.kind==='model'||dialog?.kind==='connection'
 const showEntry=dialog?.kind==='new'||dialog?.kind==='batch'||editModel&&editSection==='connection'
 const showPolicy=editModel&&editSection==='policy'&&activeModel&&savedPolicy
 const linkedDialogConnection=dialog?.kind==='batch'?connectionList.find(item=>item.id===dialog.id):undefined
 const inert=dialog?{inert:''}:{}
 return <div className="unified-models">
  <div className="model-list-heading" {...inert}>
   <span className="muted">{data?copy("{{enabled}} 个已启用 · {{total}} 个模型", {enabled: models.filter(model=>isEnabled(model,policyFor(model,data))).length, total: models.length}):copy("读取模型中…")}</span>
   <PageActions target={actionTarget} active={active}><div className="inline-actions model-list-actions" {...inert}>
    {onOpenRouting&&<button type="button" className="btn model-routing-link" disabled={!!sorting} onClick={onOpenRouting}>{copy("智能路由设置")}</button>}
    <button type="button" className="btn" disabled={busy||!!sorting} onClick={()=>void load()}>{copy("刷新")}</button>
    <button type="button" className="btn" ref={sortButton} disabled={!platformAdmin||busy||!!sorting||models.length<2}
     title={platformAdmin?undefined:copy("仅平台管理员可调整目录顺序")} onClick={startOrder}>{copy("调整顺序")}</button>
    <button type="button" className="btn primary" disabled={!platformAdmin||!data||busy||!!sorting}
     title={platformAdmin?undefined:copy("仅平台管理员可添加型号")} onClick={()=>open('new')}>{copy("添加模型")}</button>
   </div></PageActions>
  </div>
  {!dialog&&status.error&&<ErrorBanner>{copy(status.error)}</ErrorBanner>}
  {status.notice&&!dialog&&<p role="status" className="asset-notice">{copy(status.notice)}</p>}
  {data&&connections&&<div {...inert}>
   {models.length===0?<p className="muted">{copy("尚未添加模型。")}</p>:<div className="model-card-list" ref={modelList} aria-label={copy("可用模型")}>
    <div className="managed-model-row model-row-head" aria-hidden="true"><span>{copy("模型")}</span><span>{copy("供应商与来源")}</span><span>{copy("状态")}</span><span>{copy("操作")}</span></div>
    {ordered.map((model,index)=>{
     const label=nameOf(model),policy=policyFor(model,data),native=nativeSourceFor(model,data)
     const connection=connectionFor(policy,connections),enabled=isEnabled(model,policy)
     const legacy=model.provider==='deepseek-official'&&!policy.source_ref&&!connection&&!data.model_policies?.[model.id]?.managed
     const legacySource=legacy?(data.key_state?.tenant_configured||data.connection?.api_base?copy("来自原租户配置，尚未接管"):copy("来自底座，尚未接管")):undefined
     const source=native?copy("原生来源"):connection?copy("租户连接"):policy.source_ref?copy("原生来源暂不可用或未获授权"):legacySource||copy("来源待核对")
     const block=verificationBlock(model,data,connections,copy)
     return <article className="managed-model-card managed-model-row" key={model.id} aria-label={label}>
      <div>
       <div className="managed-model-title"><h3>{label}</h3>{projection?.selected===model.id&&<span className="badge primary">{copy("默认")}</span>}</div>
       <p className="managed-model-id">{model.model}</p>
       {!!projection?.aliases[model.id]?.length&&<small className="muted">{copy("兼容旧型号：")}{projection.aliases[model.id].join('、')}</small>}
      </div>
      <div className="managed-model-source">{providerLabel(model,data)}<small>{source}</small></div>
      <span className={enabled?'model-ready':'muted'}>{enabled?copy("已启用"):copy("已停用")}</span>
      <div className="inline-actions managed-model-actions">
       {sorting?<div className="inline-actions model-card-order" role="group" aria-label={copy("{{name}}顺序", {name: label})}>
        <button type="button" className="btn sm" aria-label={copy("{{name}}上移", {name: label})} disabled={busy||index===0} onClick={event=>moveCard(model.id,-1,event.currentTarget)}>{copy("上移")}</button>
        <button type="button" className="btn sm" aria-label={copy("{{name}}下移", {name: label})} disabled={busy||index===ordered.length-1} onClick={event=>moveCard(model.id,1,event.currentTarget)}>{copy("下移")}</button>
       </div>:<>
        <button type="button" className="btn sm" disabled={busy||!!policy.source_ref&&!native} onClick={()=>open('model',model.id)}>{copy("编辑")}</button>
        <button type="button" className="btn sm" disabled={busy} title={block||undefined} onClick={()=>openTest(model)}>{copy("测试")}</button>
        <button type="button" className="btn sm" disabled={busy} onClick={()=>open('source',model.id)}>{copy("来源")}</button>
       </>}
      </div>
     </article>
    })}
   </div>}
   {sorting&&<div className="model-entry-actions">
    <button type="button" className="btn" disabled={busy} onClick={cancelOrder}>{copy("取消调整")}</button>
    <button type="button" className="btn primary" disabled={busy||!orderDirty} onClick={()=>void saveOrder()}>{copy("保存顺序")}</button>
   </div>}
   {!!connectionList.length&&<section className="card model-connections" aria-label={copy("供应商连接")}>
    <h3>{copy("供应商连接")}</h3>
    {connectionList.map(connection=>{
     const associated=models.filter(model=>policyFor(model,data).connection_id===connection.id)
     return <div className="model-connection-row" key={connection.id}>
      <div>{connection.name||connection.provider}<small>{copy("{{count}} 个型号共用", {count:associated.length})}</small></div>
      <div className="inline-actions">
       <button type="button" className="btn sm" disabled={busy||!!sorting||!associated.length} onClick={()=>open('connection',associated[0].id)}>{copy("连接设置")}</button>
       <button type="button" className="btn sm" disabled={!platformAdmin||busy||!!sorting} title={platformAdmin?undefined:copy("仅平台管理员可维护型号目录")} onClick={()=>open('batch',connection.id)}>{copy("管理型号")}</button>
      </div>
     </div>
    })}
   </section>}
  </div>}
  {dialog&&dialogTitle&&data&&connections&&<AssetModal title={dialogTitle} onClose={closeDialog}>
   <div className="model-dialog" ref={dialogBody}>
    {activeModel&&<p className="model-dialog-caption muted">{nameOf(activeModel)} · {native?copy("原生来源"):providerLabel(activeModel,data)}</p>}
    {linkedDialogConnection&&<p className="model-dialog-caption muted">{linkedDialogConnection.name||linkedDialogConnection.provider}{copy(" · 当前租户连接")}</p>}
    {status.error&&<ErrorBanner>{copy(status.error)}</ErrorBanner>}
    {editModel&&activeModel&&!native&&<div role="group" aria-label={copy("编辑分区")} className="model-edit-sections inline-actions">
     {([['policy',copy("模型参数")],['connection',copy("连接设置")]] as const).map(([section,label])=><button type="button" className="btn sm" aria-pressed={editSection===section} key={section} disabled={busy} onClick={()=>{
      if(editSection===section)return
      if(dirty){setSectionWarning(true);return}
      setEditSection(section);setSectionWarning(false);update({error:''})
     }}>{label}</button>)}
    </div>}
    {sectionWarning&&<p role="alert">{copy("请先保存当前分区，或取消后重新打开。")}</p>}
    {showPolicy&&activeModel&&platformAdmin&&<div className="model-name-editor">
     <label className="model-policy-field">{copy("显示名称")}<input className="cfg-input" maxLength={80}
      value={nameDraft??nameOf(activeModel)} disabled={busy} onChange={event=>{
       setNameDraft(event.target.value);setDiscard(false);update({error:'',notice:''})
      }}/></label>
     <button type="button" className="btn" disabled={busy||!nameDirty||!nameDraft?.trim()} onClick={()=>void saveName()}>{copy("保存名称")}</button>
     {status.notice&&<small role="status">{copy(status.notice)}</small>}
    </div>}
    {nameDirty&&draft&&<p className="muted">{copy("请先保存显示名称，再保存模型参数。")}</p>}
    {showPolicy&&<ModelPolicyEditor model={activeModel} data={data} connections={connections} policy={draft?.value??savedPolicy} dirty={!!draft} busy={busy} conflict={conflict}
     isDefault={projection?.selected===activeModel.id} nameDirty={nameDirty} onChange={change} onRevert={()=>{setPolicyDraft(null);setSectionWarning(false);update({error:''})}}
     onSave={()=>void persist()} onDefault={()=>void persist(true)} onClose={closeDialog}/>}
    {showEntry&&<ModelEntryEditor key={`${dialog.kind}:${dialog.id}`} request={request} model={editModel?activeModel:undefined} settings={data} connections={connections}
     connectionId={dialog.kind==='batch'?dialog.id:undefined} onEditState={entryReport} onClose={closeDialog} onSaved={()=>{endDialog();void load()}}/>}
    {dialog.kind==='source'&&activeModel&&<ModelSourceDetails model={activeModel} data={data} connections={connections} aliases={projection?.aliases[activeModel.id]}/>}
    {dialog.kind==='test'&&activeModel&&(testing?<><p role="status">{copy("正在测试已保存的型号…")}</p><div className="model-entry-actions"><button type="button" className="btn" onClick={endDialog}>{copy("取消测试")}</button></div></>
     :currentResult?<><VerifyReceipt model={activeModel} result={currentResult}/>{testBlock&&<p role="status">{testBlock}</p>}<div className="model-entry-actions"><button type="button" className="btn" disabled={!!testBlock} onClick={()=>void verify(activeModel)}>{copy("重新测试")}</button></div></>
     :testBlock&&<p role="status">{testBlock}</p>)}
    {discard&&<div className="model-discard">
     <p role="alert">{copy("这页有未保存的修改。")}</p>
     <div className="model-entry-actions"><button type="button" className="btn" ref={continueEdit} onClick={()=>{setDiscard(false);setSectionWarning(false);requestAnimationFrame(()=>dialogBody.current?.closest('.asset-modal')?.querySelector<HTMLButtonElement>('.asset-modal-header button')?.focus())}}>{copy("继续编辑")}</button>
      <button type="button" className="btn primary" onClick={endDialog}>{copy("放弃并关闭")}</button></div>
    </div>}
   </div>
  </AssetModal>}
 </div>
}

export function modelEntryRequestId(random:Pick<Crypto,'getRandomValues'>&Partial<Pick<Crypto,'randomUUID'>>=globalThis.crypto){
 if(typeof random?.randomUUID==='function')return random.randomUUID()
 if(typeof random?.getRandomValues!=='function')throw Error('当前浏览器无法生成请求标识，请使用支持安全随机数的浏览器。')
 const bytes=random.getRandomValues(new Uint8Array(16));bytes[6]=(bytes[6]&15)|64;bytes[8]=(bytes[8]&63)|128
 const hex=Array.from(bytes,value=>value.toString(16).padStart(2,'0')).join('')
 return `${hex.slice(0,8)}-${hex.slice(8,12)}-${hex.slice(12,16)}-${hex.slice(16,20)}-${hex.slice(20)}`
}

type EntryDraft={name:string;model:string;connection_id:string;connection_name:string;provider:string;api_base:string;api_key:string;transport?:Transport}
export function ModelEntryEditor({request,model,settings,connections,connectionId,onClose,onSaved,onEditState}:{request:Request;model?:Model;settings:Settings;connections:Connections;connectionId?:string;onClose:()=>void;onSaved:()=>void;onEditState?:Reporter}){
 const copy = useModelCopy()
 const lifetime=useModelRequestScope(request),platformAdmin=accountForRequest(request)?.permissions?.includes('platform:admin')===true
 const chatConnections=connections.items.filter(item=>Array.isArray(item.capabilities)&&item.capabilities.includes('chat'))
 const initialConnection=connections.items.find(item=>item.id===(connectionId||(model?settings.model_policies?.[model.id]?.connection_id||model.connection_id:chatConnections[0]?.id)))
 const [draft,setDraft]=useState<EntryDraft>({name:'',model:model?.model||'',connection_id:initialConnection?.id||'',connection_name:initialConnection?.name||'',provider:initialConnection?.provider||model?.provider||'',api_base:initialConnection?.api_base||'',api_key:'',transport:transportDefaults(initialConnection?.transport)})
 const [busy,setBusy]=useState(false),[error,setError]=useState(''),[pending,setPending]=useState(false),[catalog,setCatalog]=useState<{id:string;display_name?:string}[]|null>(null),[selected,setSelected]=useState<string[]>([]),[manual,setManual]=useState(''),[catalogRevision,setCatalogRevision]=useState<number|null>(null)
 const owner=useRef(lifetime.owner),requestId=useRef<string|null>(null),command=useRef<{ids:string[];connectionId:string;apiBase:string;transport?:Transport}|null>(null)
 const owned=owner.current===lifetime.owner, connection=connections.items.find(item=>item.id===draft.connection_id),batch=!!connectionId
 const transport=transportDefaults(draft.transport)
 const dirty=owned&&(!!draft.api_key||!!manual||selected.length>0||!!draft.name||draft.model!==(model?.model||'')||draft.api_base!==(initialConnection?.api_base||'')||draft.connection_id!==(initialConnection?.id||'')||draft.provider!==(initialConnection?.provider||model?.provider||'')||draft.connection_name!==(initialConnection?.name||'')||signature(transport)!==signature(transportDefaults(initialConnection?.transport)))
 // Publish the entry draft before an immediate Escape reaches the parent dialog.
 useLayoutEffect(()=>{
  onEditState?.({dirty:dirty||pending,busy:busy||pending})
  return ()=>onEditState?.(emptyEdit)
 },[dirty,busy,pending,onEditState])
 const edit=(patch:Partial<EntryDraft>)=>{if(!owned||!lifetime.current()||busy||pending)return;requestId.current=null;setDraft(previous=>({...previous,...patch}))}
 const discover=async()=>{if(!owned||!lifetime.current()||busy||pending||!draft.connection_id)return;const task=lifetime.begin(),url=centralTenantEndpoint(`${endpoint}/connections/${encodeURIComponent(draft.connection_id)}/models`);if(!url)return;setBusy(true);setError('');try{const result=await task.request(url) as {connection_revision:number;items:{id:string;display_name?:string}[]};if(!Array.isArray(result.items))throw Error(copy("上游目录回执无效"));if(result.connection_revision!==connections.revision)throw Error(copy("连接已变化，请刷新后重新核对目录"));if(task.current()){setCatalog(result.items);setCatalogRevision(result.connection_revision)}}catch(error){if(task.current())setError(copy("目录读取失败：")+modelErrorMessage(error)+copy("；已有型号保持，仍可手填准确ID。"))}finally{if(task.current())setBusy(false)}}
 const ids=batch?[...new Set([...selected,...manual.split(/[\n,，]+/).map(value=>value.trim()).filter(Boolean)])].filter(id=>!settings.catalog.some(item=>item.model===id&&item.provider===draft.provider&&(settings.model_policies?.[item.id]?.connection_id||item.connection_id)===draft.connection_id)):[draft.model.trim()]
 const models=ids.map(upstream=>{const existing=model||settings.catalog.find(item=>item.model===upstream&&item.provider===draft.provider&&(settings.model_policies?.[item.id]?.connection_id||item.connection_id)===draft.connection_id);return {id:existing?.id||'',provider:draft.provider,model:upstream,...(existing?{...(existing.display_name!==undefined?{display_name:existing.display_name}:{}),...(existing.description!==undefined?{description:existing.description}:{}),...(existing.capabilities!==undefined?{capabilities:existing.capabilities}:{})}:{display_name:batch?catalog?.find(item=>item.id===upstream)?.display_name||upstream:draft.name.trim(),capabilities:['chat']})}})

 const readSaved=async(task:ReturnType<typeof lifetime.begin>)=>{const expected=command.current;if(!expected)throw Error(copy("缺少待核对的提交引用"));const [value,linked]=await Promise.all([withTimeout(task.request(centralTenantEndpoint(endpoint)!)),withTimeout(task.request(centralTenantEndpoint(endpoint+'/connections')!))]) as [Settings,Connections];if(!expected.ids.every(id=>value.catalog.some(item=>item.id===id)&&value.model_policies?.[id]?.connection_id===expected.connectionId)||!linked.items.some(item=>item.id===expected.connectionId&&item.api_base===expected.apiBase&&item.configured&&(!expected.transport||signature(transportDefaults(item.transport))===signature(expected.transport))))throw Error(copy("提交已保存，但对象读回未确认；草稿保留，请继续核对。"));if(task.current()){setPending(false);setDraft(previous=>({...previous,api_key:''}));onSaved()}}
 const checkResult=async()=>{if(!owned||!lifetime.current()||busy||!requestId.current)return;const task=lifetime.begin(),url=centralTenantEndpoint(`${endpoint}/entries/${encodeURIComponent(requestId.current)}`);if(!url)return;setBusy(true);setError('');try{const value=await task.request(url) as {saved:boolean;model_ids:string[]};if(!value.saved||!command.current?.ids.every(id=>value.model_ids?.includes(id)))throw Error(copy("提交结果未确认，请保留当前草稿继续核对"));await readSaved(task)}catch(error){if(task.current()){if(Number((error as {httpStatus?:number;status?:number})?.httpStatus??(error as {status?:number})?.status)===404&&((error as {code?:string})?.code==='request_not_found'||(error as {detail?:string})?.detail==='request_not_found'||/request_not_found/.test(String(error)))){setPending(false);command.current=null;requestId.current=null;setError(copy("已确认此请求尚未写入，原草稿保留，可以继续编辑或保存。"))}else setError(modelErrorMessage(error))}}finally{if(task.current())setBusy(false)}}
 const save=async()=>{if(!owned||!lifetime.current()||busy||pending||!ids.length||ids.some(id=>!id.trim())||ids.length>64||!batch&&!model&&!draft.name.trim()||catalogRevision!==null&&catalogRevision!==connections.revision)return;const task=lifetime.begin(),url=centralTenantEndpoint(endpoint+'/entries');if(!url)return;setBusy(true);setError('');try{requestId.current??=modelEntryRequestId();const id=draft.connection_id||'connection-'+requestId.current
  const entries=models.map((item,index)=>({...item,id:item.id||`model-${requestId.current}-${index+1}`}))
  const policies=Object.fromEntries(entries.map(item=>[item.id,{...defaultPolicy({...item,connection_id:id}),...settings.model_policies?.[item.id],connection_id:id,managed:true}]))
  const connectionChanged=!connection||draft.api_base!==connection.api_base||draft.connection_name!==connection.name||!!draft.api_key.trim()||draft.provider==='openai-compatible'&&signature(transport)!==signature(transportDefaults(connection.transport))
  command.current={ids:entries.map(item=>item.id),connectionId:id,apiBase:draft.api_base,...draft.provider==='openai-compatible'?{transport}:{}}
  await task.request(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({request_id:requestId.current,expected:{catalog_revision:settings.catalog_revision,connection_revision:settings.connection_revision,policy_revision:settings.policy_revision},models:entries,...(connectionChanged?{connection:{id,provider:draft.provider,name:draft.connection_name||draft.provider,api_base:draft.api_base,capabilities:['chat'],...draft.provider==='openai-compatible'?{transport}:{},...(draft.api_key.trim()?{api_key:draft.api_key.trim()}:{})}}:{}),policies})})
  await readSaved(task)
 }catch(error){if(task.current()){const definite=[400,401,403,404,409,422].includes(Number((error as {httpStatus?:number;status?:number})?.httpStatus??(error as {status?:number})?.status))||/\b(?:400|401|403|404|409|422)\b|revision_conflict|invalid_|forbidden/.test(String(error));const uncertain=!definite&&command.current!==null;if(uncertain)setPending(true);setError(modelErrorMessage(error)+(uncertain?copy("；提交结果未知，请先核对提交结果，暂不更改或重新提交。"):''))}}finally{if(task.current())setBusy(false)}}
 const providers=settings.providers?.map(item=>({id:item.id,name:item.label}))||connections.providers||[]
 return <section className="model-entry-editor" aria-label={batch?copy("型号目录"):model?copy("连接设置表单"):copy("新增模型表单")}>{error&&<ErrorBanner>{copy(error)}</ErrorBanner>}<fieldset className="model-draft model-entry-grid" disabled={busy||pending||!owned}>
  {!batch&&!model&&<>
   <label>{copy("显示名称")}<input className="cfg-input" disabled={!platformAdmin} maxLength={80} value={owned?draft.name:''} onChange={event=>edit({name:event.target.value})}/></label>
   <label>{copy("准确型号 ID")}<input className="cfg-input" disabled={!platformAdmin} value={owned?draft.model:''} onChange={event=>edit({model:event.target.value})}/></label>
  </>}
  <label>{copy("供应商连接")}<select className="cfg-select" disabled={batch} value={owned?draft.connection_id:''} onChange={event=>{const chosen=connections.items.find(item=>item.id===event.target.value);edit({connection_id:event.target.value,provider:chosen?.provider||model?.provider||'',connection_name:chosen?.name||'',api_base:chosen?.api_base||'',api_key:'',transport:transportDefaults(chosen?.transport)})}}><option value="">{copy("新增连接")}</option>{chatConnections.filter(item=>!model||item.provider===model.provider).map(item=><option key={item.id} value={item.id}>{item.name||item.id} · {item.provider}</option>)}</select></label>
  <label>{copy("供应商")}<select className="cfg-select" value={owned?draft.provider:''} disabled={!!draft.connection_id||!!model} onChange={event=>edit({provider:event.target.value})}><option value="">{copy("选择后台提供的供应商")}</option>{providers.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}{draft.provider&&!providers.some(item=>item.id===draft.provider)&&<option value={draft.provider}>{draft.provider}</option>}</select></label>
  {!batch&&<>
   <label>{copy("连接名称")}<input className="cfg-input" maxLength={80} value={owned?draft.connection_name:''} onChange={event=>edit({connection_name:event.target.value})}/></label>
   <label>{copy("API 地址")}<input aria-label={copy("API 地址")} className="cfg-input" value={owned?draft.api_base:''} onChange={event=>edit({api_base:event.target.value})}/><small>{copy("填写基础地址，不含 /chat/completions；网关选择 OpenAI 兼容供应商。")}</small></label>
   <label className="model-entry-wide">API Key<input aria-label="API Key" className="cfg-input" type="password" autoComplete="new-password" value={owned?draft.api_key:''} placeholder={connection?.configured?copy("留空使用已保存凭据"):copy("填写新的 API Key")} onChange={event=>edit({api_key:event.target.value})}/><small>{credentialText(connection,copy)}{connection?.configured&&<>{copy(" · 添加人 ")}{connection.key_added_by||copy("未记录")} · {date(connection.key_added_at)}</>}</small></label>
  </>}
  {!batch&&draft.provider==='openai-compatible'&&<>
   <label>{copy("接口模板")}<select aria-label={copy("接口模板")} className="cfg-select" value={transport.profile} onChange={e=>edit({transport:{...transport,profile:e.target.value as Transport['profile'],...(e.target.value==='gateway-v1'?{allow_private_http:true,thinking:'disabled' as const}:{})}})}><option value="standard">{copy("标准 OpenAI Chat")}</option><option value="gateway-v1">{copy("内网网关兼容 v1")}</option></select><small>{copy("兼容空字段和 matched_stop 元数据；仍校验工具参数、用量和完整结束。")}</small></label>
   <label>{copy("认证格式")}<select aria-label={copy("认证格式")} className="cfg-select" value={transport.auth} onChange={e=>edit({transport:{...transport,auth:e.target.value as Transport['auth']}})}><option value="bearer">Bearer + API Key</option><option value="raw">{copy("直接使用 API Key")}</option></select></label>
   <label>{copy("Host 请求头")}<input aria-label={copy("Host 请求头")} className="cfg-input" value={owned?transport.host:''} placeholder={copy("留空使用地址中的主机")} onChange={e=>edit({transport:{...transport,host:e.target.value}})}/><small>{copy("仅在网关要求指定 Host 时填写；连接目标仍为 API 地址。")}</small></label>
   <label>{copy("思考参数")}<select aria-label={copy("思考参数")} className="cfg-select" value={transport.thinking} onChange={e=>edit({transport:{...transport,thinking:e.target.value as Transport['thinking']}})}><option value="inherit">{copy("沿用本次请求")}</option><option value="omit">{copy("不发送思考参数")}</option><option value="disabled">{copy("默认关闭")}</option><option value="enabled">{copy("默认开启")}</option></select><small>{copy("显式模型策略优先；不支持的参数会明确报错。")}</small></label>
   <label className="model-entry-wide"><span className="model-policy-switch"><input aria-label={copy("允许私网 HTTP")} type="checkbox" checked={transport.allow_private_http} onChange={e=>edit({transport:{...transport,allow_private_http:e.target.checked}})}/>{copy("允许私网 HTTP")}</span><small>{copy("仅允许明确的 10/172.16–31/192.168 数字地址；外部地址仍用 HTTPS。")}</small></label>
  </>}
 </fieldset>{batch&&<div className="model-directory-choice"><button className="btn" disabled={busy||pending||!connection?.configured} onClick={()=>void discover()}>{copy("读取已保存连接的型号目录")}</button>{catalog?.length===0&&<p className="muted">{copy("上游没有返回型号；现有目录保留。")}</p>}{catalog&&<div className="model-directory-options">{catalog.map(item=>{const exists=settings.catalog.some(existing=>existing.model===item.id&&existing.provider===draft.provider&&(settings.model_policies?.[existing.id]?.connection_id||existing.connection_id)===draft.connection_id);return <label key={item.id}><input type="checkbox" disabled={busy||pending||exists} checked={exists||selected.includes(item.id)} onChange={event=>{requestId.current=null;setSelected(event.target.checked?[...selected,item.id]:selected.filter(id=>id!==item.id))}}/>{item.display_name||item.id}<small>{item.id}{exists?copy(" · 已添加"):''}</small></label>})}</div>}<label className="model-policy-field">{copy("手动添加准确 ID（每行一个）")}<textarea className="cfg-textarea" tabIndex={busy||pending?-1:0} disabled={busy||pending} value={owned?manual:''} onChange={event=>{requestId.current=null;setManual(event.target.value)}} rows={3}/></label></div>}
 {ids.length>64&&<p role="alert">{copy("每次最多添加 64 个型号，请分批选择。")}</p>}<p className="muted">{connection?copy("此连接由 {{count}} 个型号共用。", {count: connection.model_ids?.length??settings.catalog.filter(item=>(settings.model_policies?.[item.id]?.connection_id||item.connection_id)===connection.id).length}):''}{connection&&!batch?copy("修改地址或凭据会影响这些型号。"):''}{!model?copy(" 新增型号不改变默认标签。"):''}</p><div className="model-entry-actions">{pending&&<button type="button" className="btn" disabled={busy} onClick={()=>void checkResult()}>{copy("核对提交结果")}</button>}<button type="button" className="btn" disabled={busy||pending} onClick={onClose}>{copy("取消")}</button><button type="button" className="btn primary" disabled={busy||pending||!owned||!models.length||ids.some(id=>!id.trim())||models.length>64||!batch&&!model&&!draft.name.trim()||!draft.provider||!draft.api_base.trim()} onClick={()=>void save()}>{busy?copy("保存并核对…"):batch?copy("添加所选型号"):model?copy("保存连接"):copy("保存模型与连接")}</button></div></section>
}

type SpecialRecord={retired?:boolean;retirement_source?:string;reason_code?:string;id:string;name:string;model:string;kind:string;location:string;call_id:string;revision:number;enabled:boolean;configured:boolean;available:boolean|null;api_base?:string;protocol?:string;credential?:{masked_key?:string;added_by?:string|null;added_at?:string|null};fields:string[]}
export function SpecialModelsPanel({request,onEditState,actionTarget,active=true}:{request:Request;onEditState?:Reporter;actionTarget?:HTMLElement|null;active?:boolean}){
 const copy = useModelCopy()
 const lifetime=useModelRequestScope(request)
 const [stored,setStored]=useState<{scope:object;items:SpecialRecord[];warnings?:{kind:string;code:string}[]}|null>(null)
 const [drafts,setDrafts]=useState<{scope:object;items:Record<string,{enabled:boolean;credentials:Record<string,string>}>}|null>(null)
 const [state,setState]=useState<{scope:object;busy:boolean;error:string;notice:string}>({scope:lifetime.scope,busy:false,error:'',notice:''})
 const [retirementFilter,setRetirementFilter]=useState<'all'|'retired'|'current'>('all')
 const records=stored?.scope===lifetime.scope?stored.items:null,values=drafts?.scope===lifetime.scope?drafts.items:{},ui=state.scope===lifetime.scope?state:{busy:false,error:'',notice:''}
 const update=(patch:Partial<typeof state>)=>{if(lifetime.current())setState(previous=>({scope:lifetime.scope,busy:false,error:'',notice:'',...(previous.scope===lifetime.scope?previous:{}),...patch}))}
 const load=async()=>{const task=lifetime.begin(),url=centralTenantEndpoint(endpoint+'/special');if(!url)return;update({busy:true,error:''});try{const result=await task.request(url) as {items:SpecialRecord[];warnings?:{kind:string;code:string}[]};if(!Array.isArray(result.items))throw Error(copy("专用模型清单回执不完整"));if(task.current())setStored({scope:lifetime.scope,items:result.items,warnings:result.warnings})}catch(error){if(task.current())update({error:modelErrorMessage(error)})}finally{if(task.current())update({busy:false})}}
 useEffect(()=>{void load()},[lifetime.scope]);useReport(Object.keys(values).length>0,ui.busy,onEditState)
 const change=(item:SpecialRecord,patch:{enabled?:boolean;credentials?:Record<string,string>})=>{if(lifetime.current()&&!ui.busy&&!item.retired)setDrafts({scope:lifetime.scope,items:{...values,[item.id]:{...(values[item.id]||{enabled:item.enabled,credentials:{}}),...patch}}})}
 const save=async(item:SpecialRecord)=>{const value=values[item.id];if(item.retired||!value||!lifetime.current()||ui.busy)return;const task=lifetime.begin(),url=centralTenantEndpoint(`${endpoint}/special/${encodeURIComponent(item.id)}`);if(!url)return;update({busy:true,error:'',notice:''});try{await task.request(url,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({expected_revision:item.revision,enabled:value.enabled,credentials:Object.fromEntries(Object.entries(value.credentials).filter(([,value])=>value.trim()))})});const result=await task.request(centralTenantEndpoint(endpoint+'/special')!) as {items:SpecialRecord[];warnings?:{kind:string;code:string}[]};const found=result.items.find(record=>record.id===item.id);if(!found||found.enabled!==value.enabled||found.revision<=item.revision)throw Error(copy("保存已提交，但读回未确认；草稿保留。"));if(task.current()){setStored({scope:lifetime.scope,items:result.items,warnings:result.warnings});setDrafts({scope:lifetime.scope,items:Object.fromEntries(Object.entries(values).filter(([id])=>id!==item.id))});update({notice:copy("{{name}} 已保存并读回；实际调用另行核验。", {name: item.name})})}}catch(error){if(task.current())update({error:modelErrorMessage(error)})}finally{if(task.current())update({busy:false})}}
 const test=async(item:SpecialRecord)=>{if(item.retired||!lifetime.current()||ui.busy||values[item.id]||!item.enabled)return;const task=lifetime.begin(),url=centralTenantEndpoint(`${endpoint}/special/${encodeURIComponent(item.id)}/test`);if(!url)return;update({busy:true,error:'',notice:''});try{const result=await task.request(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({expected_revision:item.revision})}) as {ok:boolean;status:string};if(task.current())update({notice:copy("{{name}} 配置检查：{{result}}；未执行实际识别。", {name: item.name, result: result.ok?'通过':result.status})})}catch(error){if(task.current())update({error:modelErrorMessage(error)})}finally{if(task.current())update({busy:false})}}
 return <div className="unified-models"><div className="model-list-heading"><p className="muted">{copy("调用哪个记录由消费插件明确选择，各项独立控制。")}</p><PageActions target={actionTarget} active={active}><button className="btn" disabled={ui.busy} onClick={()=>void load()}>{copy("刷新清单")}</button></PageActions></div>{ui.error&&<ErrorBanner>{ui.error}</ErrorBanner>}{stored?.scope===lifetime.scope&&stored.warnings?.some(warning=>warning.kind==='ocr'&&warning.code==='model_templates_unavailable')&&<p className="muted" role="status">{copy("文字识别模板暂不可用；其他专用模型可独立管理。")}</p>}{ui.notice&&<p role="status">{ui.notice}</p>}{!records&&!ui.error&&<p>{copy("正在读取专用模型…")}</p>}{records?.length===0&&<p>{copy("暂无可管理的专用模型记录。")}</p>}<div className="inline-actions" role="group" aria-label={copy("专用模型退役筛选")}>{([['all',copy("全部状态")],['current',copy("未退役")],['retired',copy("已退役")]] as const).map(([value,label])=><button key={value} className={'btn sm'+(retirementFilter===value?' active':'')} aria-pressed={retirementFilter===value} onClick={()=>setRetirementFilter(value)}>{label}</button>)}</div>{records?.filter(item=>retirementFilter==='all'||(item.retired===true)===(retirementFilter==='retired')).map(item=>{const draft=values[item.id],enabled=draft?.enabled??item.enabled;return <section className="card managed-model-card" key={item.id}><div className="managed-model-head"><div><h3>{item.name}{item.retired&&<span className="muted">{copy(" · 已退役")}</span>}</h3><p className="managed-model-id">{item.model} · {item.location==='local'?copy("本地"):copy("云端")} · {item.kind.toUpperCase()}</p></div><label className="switch"><input type="checkbox" aria-label={copy("启用{{name}}", {name: item.name})} checked={enabled} disabled={ui.busy||item.retired===true||item.location==='local'&&item.available===false} onChange={event=>change(item,{enabled:event.target.checked})}/><span/></label></div><p className="muted">{copy("公开调用标识 ")}<code>{item.call_id}</code> · {item.retired?copy("继承 OCR 插件退役，保留历史与凭据"):item.available===true?copy("环境已就绪"):item.available===false?copy("环境不可用"):copy("可用性待实际调用检测")}{item.location!=='local'&&` · ${item.configured?copy("凭据已保存"):copy("缺少凭据")}`}</p><div className="managed-model-credential">{item.location==='local'?copy("本地记录不需要云端凭据"):item.configured?copy("已保存 · ")+(item.credential?.masked_key||'••••••••'):copy("尚未配置凭据")}<small>{copy("添加人 ")}{item.credential?.added_by||copy("未记录")}{copy(" · 添加时间 ")}{date(item.credential?.added_at)}</small></div><details className="advanced"><summary>{copy("接口与凭据")}</summary><p className="managed-model-id">{item.api_base||copy("本地方法")} · {item.protocol||copy("协议由提供方维护")}</p><div className="model-entry-grid">{item.fields.map(field=><label key={field}>{copy("更新 ")}{field}<input className="cfg-input" type="password" autoComplete="new-password" value={draft?.credentials[field]||''} placeholder={copy("留空使用已保存凭据")} disabled={ui.busy||item.retired===true} onChange={event=>change(item,{credentials:{...draft?.credentials,[field]:event.target.value}})}/></label>)}</div></details><div className="managed-model-footer"><span className="muted">{draft?copy("有未保存修改"):copy("停用保留配置；失败不自动改选其他记录")}</span><div className="inline-actions"><button className="btn sm" disabled={ui.busy||item.retired===true||!!draft||!item.enabled} title={copy("只检查此项配置，实际识别从消费插件调用")} onClick={()=>void test(item)}>{copy("测试")}</button>{draft&&<button className="btn sm" disabled={ui.busy} onClick={()=>setDrafts({scope:lifetime.scope,items:Object.fromEntries(Object.entries(values).filter(([id])=>id!==item.id))})}>{copy("放弃修改")}</button>}<button className="btn primary sm" disabled={ui.busy||item.retired===true||!draft} onClick={()=>void save(item)}>{copy("保存此项")}</button></div></div></section>})}</div>
}

export function ModelRulesPanel({request,onEditState}:{request:Request;onEditState?:Reporter}){
 const copy = useModelCopy()
 const lifetime=useModelRequestScope(request)
 type Rules={chat_models:Record<string,string>;plugin_model:string;selection_mode:string;purposes:Record<string,string>;smart_routing?:boolean}
 const [state,setState]=useState<{scope:object;data:Settings;draft:Rules}|null>(null),[ui,setUi]=useState<{scope:object;busy:boolean;error:string;notice:string}>({scope:lifetime.scope,busy:false,error:'',notice:''})
 const owned=state?.scope===lifetime.scope?state:null,status=ui.scope===lifetime.scope?ui:{busy:false,error:'',notice:''}
 const projection=(data:Settings):Rules=>({
  chat_models:{...data.chat_models},plugin_model:data.plugin_model||'',
  selection_mode:data.selection_mode||'default',purposes:{...data.purposes},
  ...(data.configuration_scope==='tenant'&&typeof data.smart_routing==='boolean'?{smart_routing:data.smart_routing}:{}),
 })
 const update=(patch:Partial<typeof ui>)=>{if(lifetime.current())setUi(previous=>({...previous,scope:lifetime.scope,...patch}))}
 const load=async()=>{const url=centralTenantEndpoint(endpoint);if(!url)return;const task=lifetime.begin();update({busy:true,error:''});try{const data=await task.request(url) as Settings;if(task.current())setState(previous=>({scope:lifetime.scope,data,draft:previous?.scope===lifetime.scope?previous.draft:projection(data)}))}catch(error){if(task.current())update({error:modelErrorMessage(error)})}finally{if(task.current())update({busy:false})}}
 useEffect(()=>{void load()},[lifetime.scope])
 const dirty=!!owned&&signature(owned.draft)!==signature(projection(owned.data))
 useReport(dirty,status.busy,onEditState)
 const edit=(patch:Partial<Rules>)=>{if(lifetime.current()&&owned&&!status.busy)setState({...owned,draft:{...owned.draft,...patch}})}
 const save=async()=>{if(!owned||!lifetime.current()||status.busy||!dirty)return;const task=lifetime.begin(),url=centralTenantEndpoint(endpoint);if(!url)return;update({busy:true,error:'',notice:''});try{await task.request(url,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({...owned.draft,expected_revision:owned.data.catalog_revision,expected_policy_revision:owned.data.policy_revision,expected_connection_revision:owned.data.connection_revision})});const data=await task.request(url) as Settings;if(signature(projection(data))!==signature(owned.draft))throw Error(copy("保存已提交但读回未确认，草稿保留"));if(task.current()){setState({scope:lifetime.scope,data,draft:projection(data)});update({notice:copy("选模规则已保存并读回，下一轮采用。")})}}catch(error){if(task.current())update({error:modelErrorMessage(error)})}finally{if(task.current())update({busy:false})}}
 const canonicalValue=(value:string)=>owned?modelCardProjection({...owned.data,selected:value}).selected:value
 const defaultId=owned?canonicalValue(owned.data.default_model_id||owned.data.effective||owned.data.selected):''
 const inheritedModel=owned?.data.catalog.find(item=>item.id===defaultId);const inheritedLabel=inheritedModel?nameOf(inheritedModel):(owned?.data.main?.model||copy("型号未读取"))
 const options=(selected:string,emptyLabel=copy("沿用默认（{{name}}）", {name: inheritedLabel}))=>{selected=canonicalValue(selected);const items=owned?modelCardProjection(owned.data).models.filter(item=>item.enabled!==false&&owned.data.model_policies?.[item.id]?.tenant_enabled!==false&&owned.data.model_policies?.[item.id]?.allow_text!==false):[];return <><option value="">{emptyLabel}</option>{selected&&!items.some(item=>item.id===selected)&&<option disabled value={selected}>{selected}{copy(" · 已失效，请替换")}</option>}{items.map(item=><option key={item.id} value={item.id}>{nameOf(item)}</option>)}</>}
 const purposeKeys=owned?.draft.selection_mode==='purpose'
  ? [...new Set(['quick','complex',...Object.keys(owned.draft.purposes)])].filter(key=>key!=='complex'||!owned.draft.smart_routing)
  : []
 const editPurpose=(key:string,value:string)=>{
  if(!owned)return
  const purposes={...owned.draft.purposes}
  if(value)purposes[key]=value
  else delete purposes[key]
  edit({purposes})
 }
 return <section className="model-rules-panel" aria-label={copy("设备与用途选模")}>
  <section className="card model-routing-first" aria-labelledby="model-smart-routing-heading">
   <div className="section-head">
    <h3 id="model-smart-routing-heading" tabIndex={-1}>{copy("智能路由")}</h3>
    {owned?.draft.smart_routing!==undefined&&<span className="model-policy-switch">{owned.draft.smart_routing?copy("已开启"):copy("已关闭")}<label className="switch">
     <input type="checkbox" aria-label={copy("智能路由")} checked={owned.draft.smart_routing} disabled={status.busy}
      onChange={event=>edit({smart_routing:event.target.checked})}/><span/>
    </label></span>}
   </div>
   {status.error&&<ErrorBanner>{copy(status.error)}</ErrorBanner>}
   {!owned&&!status.error&&<p>{copy("正在读取选模规则…")}</p>}
   {owned&&(owned.draft.smart_routing===undefined?<p className="muted">{copy("当前服务尚未提供智能路由设置。")}</p>:<>
    <p className="muted">{copy("适用于选择「跟随平台」的对话。复杂比较和已确认的深度研究可用增强模型。")}</p>
    {owned.draft.smart_routing&&<label className="model-policy-field model-enhanced-model">{copy("增强模型")}<select className="cfg-select" value={canonicalValue(owned.draft.purposes.complex||'')} disabled={status.busy}
      onChange={event=>editPurpose('complex',event.target.value)}>
      {options(owned.draft.purposes.complex||'',copy("沿用原模型"))}
     </select><small>{owned.draft.purposes.complex?copy("用于复杂分析与成稿"):copy("未指定增强模型，沿用原选模。")}</small>
    </label>}
   </>)}
   {owned&&<div className="managed-model-footer">
    <span className="muted" role="status">{status.notice||(dirty?copy("有未保存规则"):copy("显式选择优先；用途沿现有可信分类"))}</span>
    <div className="inline-actions">
     <button type="button" className="btn" disabled={status.busy||!dirty} onClick={()=>setState({...owned,draft:projection(owned.data)})}>{copy("放弃规则修改")}</button>
     <button type="button" className="btn primary" disabled={status.busy||!dirty||typeof owned.data.policy_revision!=='number'} onClick={()=>void save()}>{copy("保存选模规则")}</button>
    </div>
   </div>}
  </section>
  {owned&&<section className="card model-device-rules" aria-labelledby="model-device-heading">
   <div className="section-head"><h3 id="model-device-heading">{copy("设备、插件与用途选模")}</h3><span className="badge">{copy("当前租户")}</span></div>
   <fieldset className="model-entry-grid" disabled={status.busy}>
    {(['desktop','mobile','plugin'] as const).map(key=>{
     const value=key==='plugin'?owned.draft.plugin_model:owned.draft.chat_models[key]||''
     return <label key={key}>{({desktop:copy("电脑对话"),mobile:copy("手机对话"),plugin:copy("插件对话")})[key]}
      <select className="cfg-select" value={canonicalValue(value)} onChange={event=>{
       if(key==='plugin')edit({plugin_model:event.target.value})
       else{
        const next={...owned.draft.chat_models}
        if(event.target.value)next[key]=event.target.value
        else delete next[key]
        edit({chat_models:next})
       }
      }}>{options(value)}</select>
     </label>
    })}
    <label>{copy("选择方式")}<select className="cfg-select" value={owned.draft.selection_mode} onChange={event=>edit({selection_mode:event.target.value})}>
     <option value="default">{copy("默认规则")}</option><option value="purpose">{copy("按用途选择")}</option>
    </select></label>
    {purposeKeys.map(key=><label key={key}>{({quick:copy("问答、查询与提取"),complex:copy("复杂分析与成稿")} as Record<string,string>)[key]||key}
     <select className="cfg-select" value={canonicalValue(owned.draft.purposes[key]||'')} onChange={event=>editPurpose(key,event.target.value)}>
      {options(owned.draft.purposes[key]||'')}
     </select>
    </label>)}
   </fieldset>
  </section>}
 </section>
}
