import {useShellMessages} from './localization/useShellMessages'
import {useEffect,useId,useRef,useState} from 'react'
import {getAccount,getToken} from './auth'
import './conversation-runtime-config.css'
type BudgetValues = {
  query_budget_s: number
  text_budget_s: number
  office_budget_s: number
  final_reply_reserve_s: number
  max_rounds: number
}
export type ConfigEditState = {dirty:boolean;busy:boolean}
export function sameConversationBudget(left:BudgetValues,right:BudgetValues) {
  return (['query_budget_s','text_budget_s','office_budget_s','final_reply_reserve_s','max_rounds'] as const).every(key=>Object.is(left[key],right[key]))
}

export function ModelManagementEntry({onOpen,blockedReason}:{onOpen?:()=>void;blockedReason?:string}) {
  return <section className="card" aria-label="模型设置入口">
    <div className="section-head"><h2>模型接入统一管理</h2></div>
    <p className="description">添加模型、维护供应商连接与密钥、设置默认模型，统一在「系统配置 → 模型管理」完成。</p>
    <p className="panel-hint">对话中仍可选择本次使用的模型。这里不重复保存连接；当前已选模型和凭据保持原值。</p>
    <button type="button" className="btn primary" disabled={!onOpen||!!blockedReason} onClick={()=>{if(onOpen&&!blockedReason)onOpen()}}>前往模型设置</button>
    {blockedReason ? <p className="muted" role="status">{blockedReason}</p> : !onOpen && <p className="muted">请从后台系统配置打开；入口不可用时联系管理员。</p>}
  </section>
}

type CatalogModel = DirectoryItem & { selected?: boolean; effective?: boolean }
type ModelSettings = {
  main: { model?: string; model_api_key?: string }
  selected: string
  effective: string
  save_effective: boolean
  model_policy_supported?: boolean
  model_selection_supported?: boolean
  model_verification_supported?: boolean
  configuration_scope?: string
  chat_models?: { desktop?: string; mobile?: string }
  plugin_model?: string
  default_model_id?: string | null
  selection_mode?: 'default' | 'purpose'
  purposes?: Record<string, string>
  connection: { name: string; api_base: string }
  catalog: CatalogModel[]
  catalog_count: number
  catalog_revision?: number
  key_state: { tenant_configured: boolean; source: string; masked: string; count: number; default_available?: boolean | null | 'unknown' }
  consumers: { plugin_id: string; label: string }[]
}

export const configurationScopeLabel = (value: ModelSettings | null, field: '密钥' | '连接') => value?.configuration_scope === 'platform_default_template' ? `平台默认模板${field}` : value?.configuration_scope === 'tenant' ? `租户配置${field}` : `${field}配置范围未确认`
export const modelErrorMessage = (error: unknown) => {
  const message = String(error)
  if (message.includes('model_disabled')) return '该模型已停用；请在模型配置中启用，或选择其他已启用模型'
  if (message.includes('model_binding_unconfirmed')) return '旧主模型绑定未确认；请先核对配置或指定真实默认模型'
  return message.replace(/[。.!！]+$/, '')
}
const MODEL_ENDPOINT = '/api/v1/settings/model'
export const modelSelectionValue = (value?: string) => !value || ['main', 'default', 'product-main'].includes(value) ? 'main' : value

/** 单次请求超时：后端重载或代理断开时不把界面永久停在“保存中”。 */
export const withTimeout = <T,>(pending: Promise<T>, ms = 15000): Promise<T> => new Promise<T>((resolve, reject) => {
  const timer = setTimeout(() => reject(new Error('请求超时，请稍后重试（服务可能正在重载）。')), ms)
  pending.then(
    (value) => { clearTimeout(timer); resolve(value) },
    (error) => { clearTimeout(timer); reject(error) },
  )
})

/** A write receipt is not the complete settings view; never retry an ambiguous write. */
export async function saveAndReadModelSettings(request: (url: string, init?: RequestInit) => Promise<unknown>, body: Record<string, unknown>, endpoint = MODEL_ENDPOINT): Promise<ModelSettings> {
  await withTimeout(request(endpoint, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }))
  try {
    return await withTimeout(request(endpoint)) as ModelSettings
  } catch {
    throw new Error('保存请求已提交，但读回未确认。请刷新配置核对；草稿保留，不自动重发。')
  }
}

type DirectoryItem = { id: string; provider: string; model: string; connection_id?: string; display_name?: string; description?: string; capabilities?: string[]; enabled?: boolean }
export const isChatModel = (item: DirectoryItem) => !item.capabilities || item.capabilities.includes('chat')
export const isEnabledChatModel = (item: DirectoryItem) => isChatModel(item) && item.enabled !== false
export const catalogDisplayName = (item: DirectoryItem) => item.display_name?.trim() || item.id
const AVAILABLE_MODELS_ENDPOINT = `${MODEL_ENDPOINT}/available`
type DirectorySnapshot = { revision: number; items: DirectoryItem[] }
const CATALOG_ENDPOINT = `${MODEL_ENDPOINT}/catalog`

export async function saveAndReadModelCatalog(request: (url: string, init?: RequestInit) => Promise<unknown>, items: DirectoryItem[], revision: number): Promise<DirectorySnapshot> {
  await withTimeout(request(CATALOG_ENDPOINT, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ items, expected_revision: revision }) }))
  try { return await withTimeout(request(CATALOG_ENDPOINT)) as DirectorySnapshot }
  catch { throw new Error('目录保存已提交，但读回未确认。请核对目录；输入保留，不自动重发。') }
}

type ModelRequest = (url: string, init?: RequestInit) => Promise<unknown>
type ModelOwner = string | ModelRequest
const modelOwner = (request: ModelRequest): ModelOwner => {
  const account = getAccount(), token = getToken()
  // Credentials remain local and are used only for an opaque equality check.
  return account?.id && account.tenant_id && token ? JSON.stringify([account.tenant_id, account.id, token]) : request
}
export function useModelRequestScope(request: ModelRequest) {
  const owner = modelOwner(request)
  const active = useRef<{owner: ModelOwner; request: ModelRequest; alive: boolean; generation: number; reads: Set<AbortController>} | null>(null)
  if (!active.current || active.current.owner !== owner || active.current.request !== request) {
    if (active.current) { active.current.alive = false; for (const read of active.current.reads) read.abort() }
    active.current = {owner, request, alive: true, generation: 0, reads: new Set()}
  }
  const scope = active.current
  const current = () => active.current === scope && scope.alive && modelOwner(request) === scope.owner
  useEffect(() => {
    scope.alive = true
    return () => { scope.alive = false; scope.generation++; for (const read of scope.reads) read.abort() }
  }, [scope])
  const begin = () => {
    const generation = ++scope.generation
    for (const read of scope.reads) read.abort()
    const isCurrent = () => current() && scope.generation === generation
    const guardedRequest: ModelRequest = async (url, init) => {
      if (!isCurrent()) throw new Error('配置请求归属已改变，旧结果不再采用。')
      const write = init?.method === 'PUT'
      const read = write ? null : new AbortController()
      const cancelRead = () => read?.abort()
      if (read) { scope.reads.add(read); if (init?.signal?.aborted) read.abort(); init?.signal?.addEventListener('abort', cancelRead, {once: true}) }
      try {
        // Aborting a read never claims to revoke a submitted write.
        const value = await request(url, read ? { ...init, signal: read.signal } : init)
        if (!isCurrent()) throw new Error('配置请求归属已改变，旧结果不再采用。')
        return value
      } finally { if (read) { scope.reads.delete(read); init?.signal?.removeEventListener('abort', cancelRead) } }
    }
    return {current: isCurrent, request: guardedRequest}
  }
  return {owner, scope, current, begin}
}


export const centralTenantEndpoint=(endpoint:string)=>{const tenant=getAccount()?.tenant_id?.trim();return tenant?`${endpoint}?tenant_id=${encodeURIComponent(tenant)}`:null}
export async function saveAndReadCentralConfig<T>(request:ModelRequest, endpoint:string, body:Record<string,unknown>):Promise<T> {
  await withTimeout(request(endpoint,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}))
  try{return await withTimeout(request(endpoint)) as T}
  catch{throw new Error('保存已提交，但读回未确认；草稿保留，请核对，不自动重发。')}
}
export {ModelRoutingReceipt,type ModelRouting} from '../../../packages/dsh-ui/model-routing-receipt'

export const temporaryModelFields = (value?: string, _allowed = true) => value?.trim() ? {requested_model: value.trim()} : {}



/** Compatibility entry only; configuration is owned by the declared management plugin. */
export function ConversationRuntimeConfigPanel(props:any){return <ModelManagementEntry onOpen={props.onOpenModelSettings}/>}

/** Compatibility entry only; configuration is owned by the declared management plugin. */
export function ModelApiPanel(props:any){return <ModelManagementEntry onOpen={props.onOpenModelSettings}/>}

/** Compatibility entry only; configuration is owned by the declared management plugin. */
export function CentralConnectionsEditor(props:any){return <ModelManagementEntry onOpen={props.onOpenModelSettings}/>}

/** Compatibility entry only; configuration is owned by the declared management plugin. */
export function CentralOcrEditor(props:any){return <ModelManagementEntry onOpen={props.onOpenModelSettings}/>}

/** Compatibility entry only; configuration is owned by the declared management plugin. */
export function CentralAsrEditor(props:any){return <ModelManagementEntry onOpen={props.onOpenModelSettings}/>}

/** Compatibility entry only; configuration is owned by the declared management plugin. */
export function ConversationRunBudgetReceipt(props:any){return <ModelManagementEntry onOpen={props.onOpenModelSettings}/>}

/** Compatibility entry only; configuration is owned by the declared management plugin. */
export function ModelVerificationPanel(props:any){return <ModelManagementEntry onOpen={props.onOpenModelSettings}/>}
export function TemporaryModelSelector({request, value, onChange, onEligibility, disabled, device, valueScopedToAccount=false}: {request:ModelRequest;valueScopedToAccount?:boolean;device?:'desktop'|'mobile';value:string;onChange:(value:string)=>void;onEligibility?:(check:()=>boolean)=>void;disabled?:boolean}) {
  const text = useShellMessages()
  const lifetime = useModelRequestScope(request)
  const admin = !!getAccount()?.id
  const permissionSignature = JSON.stringify(getAccount()?.permissions || [])
  // Permissions may change while tenant/account/token stay the same. Retire the
  // previous directory synchronously, before effects or late reads can run.
  const permissionEpoch = useRef<{owner:ModelOwner;admin:boolean;signature:string;id:object} | null>(null)
  if (!permissionEpoch.current || permissionEpoch.current.owner !== lifetime.owner || permissionEpoch.current.admin !== admin || permissionEpoch.current.signature !== permissionSignature) {
    permissionEpoch.current = {owner:lifetime.owner,admin,signature:permissionSignature,id:{}}
  }
  const permission = permissionEpoch.current
  const [catalog, setCatalog] = useState<{owner:ModelOwner;scope:object;permission:object;supported:boolean;items:CatalogModel[];defaultModelId?:string|null;device?:string} | null>(null)
  const approval = useRef<{scope:object;permission:object;supported:boolean} | null>(null)
  const [directoryState,setDirectoryState]=useState<'loading'|'ready'|'error'|'unsupported'>('loading')
  const [retryDirectory,setRetryDirectory]=useState(0)
  const currentValue = useRef(value); currentValue.current = value
  const selectionOwner = useRef(lifetime.owner)
  const sameOwner = selectionOwner.current === lifetime.owner
  useEffect(() => {
    const task = lifetime.begin()
    approval.current = null
    setDirectoryState('loading')
    if (selectionOwner.current !== lifetime.owner) {
      selectionOwner.current = lifetime.owner
      if (currentValue.current && !valueScopedToAccount) onChange('')
    }
    if (!admin) {setCatalog(null); return}
    void withTimeout(task.request(device ? `${AVAILABLE_MODELS_ENDPOINT}?device=${device}` : AVAILABLE_MODELS_ENDPOINT)).then(result=>{
      if(task.current() && permissionEpoch.current === permission) {
        const settings = result as ModelSettings
        const supported = settings.model_selection_supported === true
        setDirectoryState(supported?'ready':'unsupported')
        approval.current = {scope:lifetime.scope,permission:permission.id,supported}
        setCatalog({owner:lifetime.owner,scope:lifetime.scope,permission:permission.id,supported,device,defaultModelId:settings.default_model_id,items:(settings.catalog || []).filter(isEnabledChatModel)})
      }
    }).catch(()=>{if(task.current() && permissionEpoch.current === permission) {approval.current=null;setCatalog(null);setDirectoryState('error')}})
  }, [lifetime.scope, admin, permissionSignature, device, retryDirectory])
  const allowed = () => {
    return lifetime.current() && !!getAccount()?.id && JSON.stringify(getAccount()?.permissions || []) === permission.signature
      && approval.current?.scope === lifetime.scope && approval.current.permission === permissionEpoch.current?.id && approval.current.supported === true
  }
  // Directory availability controls new choices, never erases explicit intent.
  // The server validates captured requests without substituting a default.
  onEligibility?.(allowed)
  const ready = admin && catalog?.owner === lifetime.owner && catalog.scope === lifetime.scope && catalog.permission === permission.id && catalog.device === device && catalog.supported === true && allowed()
  const items = ready ? catalog.items : []
  const selected = sameOwner ? value : ''
  const unavailable = !!selected && ready && !items.some(item=>item.id===selected)
  const [open,setOpen]=useState(false)
  const [position,setPosition]=useState<{left:number;width:number;top?:number;bottom?:number;maxHeight:number}|null>(null)
  const wrapper=useRef<HTMLDivElement|null>(null)
  const trigger=useRef<HTMLButtonElement|null>(null)
  const options=useRef<Array<HTMLButtonElement|null>>([])
  const menuId=useId()
  const choices=ready
    ? [{id:'',name:'跟随平台'},...items.map(item=>({id:item.id,name:catalogDisplayName(item)}))]
    : []
  const active=ready && !disabled && open
  const close=(restore=false)=>{setOpen(false);if(restore)trigger.current?.focus()}
  const show=(focusLast=false)=>{
    if(disabled||!ready)return
    if(typeof window!=='undefined' && trigger.current){
      const rect=trigger.current.getBoundingClientRect(),width=Math.min(240,window.innerWidth-24)
      const above=rect.top>=window.innerHeight-rect.bottom
      setPosition({left:Math.max(12,Math.min(rect.left,window.innerWidth-width-12)),width,...(above?{bottom:Math.max(12,window.innerHeight-rect.top+8)}:{top:rect.bottom+8}),maxHeight:Math.max(0,Math.min(360,above?rect.top-20:window.innerHeight-rect.bottom-20))})
    }
    setOpen(true)
    const index=focusLast?choices.length-1:Math.max(0,choices.findIndex(item=>item.id===selected))
    if(typeof window!=='undefined')window.requestAnimationFrame(()=>options.current[index]?.focus())
  }
  const choose=(id:string)=>{
    if(!active||!allowed()||!choices.some(item=>item.id===id))return
    onChange(id);close(true)
  }
  useEffect(()=>{setOpen(false)},[lifetime.scope,permission,disabled,ready])
  useEffect(()=>{
    if(!active||typeof document==='undefined')return
    const outside=(event:PointerEvent)=>{if(!wrapper.current?.contains(event.target as Node))close()}
    const escape=(event:KeyboardEvent)=>{if(event.key==='Escape'){event.preventDefault();close(true)}}
    const moved=(event:Event)=>{if(event.type==='scroll'&&wrapper.current?.contains(event.target as Node))return;close()}
    document.addEventListener('pointerdown',outside)
    document.addEventListener('keydown',escape)
    window.addEventListener('resize',moved)
    window.addEventListener('scroll',moved,true)
    return()=>{document.removeEventListener('pointerdown',outside);document.removeEventListener('keydown',escape);window.removeEventListener('resize',moved);window.removeEventListener('scroll',moved,true)}
  },[active,lifetime.scope,permission])
  const defaultName=ready ? items.find(item=>item.id===catalog.defaultModelId) : null
  const currentName=selected ? choices.find(item=>item.id===selected)?.name || selected : defaultName ? catalogDisplayName(defaultName) : text('chat.model.choose')
  const directoryLabel = !ready ? directoryState==='error'?text('chat.model.loadFailed'):directoryState==='unsupported'?text('chat.model.unsupported'):text('chat.model.loading') : ''
  const unresolved = ready && !selected && !defaultName
  const statusLabel = unavailable ? text('chat.model.unavailable') : unresolved ? text('chat.model.pending') : directoryLabel
  const statusDetail = unavailable ? text('chat.model.originalDetail') : unresolved ? text('chat.model.unconfirmedDetail') : directoryState==='error' ? text('chat.model.failedDetail') : directoryState==='unsupported' ? text('chat.model.unsupportedDetail') : text('chat.model.loadingDetail')
  return <div className="composer-model-picker" ref={wrapper}>
    {statusLabel && <span className="composer-model-status" role="status" title={statusDetail}>{statusLabel}</span>}
    {!ready && directoryState==='error' && <button type="button" className="composer-model-retry" disabled={disabled} onClick={()=>setRetryDirectory(n=>n+1)}>{text('chat.model.retry')}</button>}
    <button ref={trigger} type="button" className="composer-model-button" aria-label={text(valueScopedToAccount?'chat.model.chooseConversation':'chat.model.chooseNext',{name:currentName})} aria-haspopup="listbox" aria-expanded={active} aria-controls={menuId} data-value={selected} disabled={disabled||!ready} onClick={()=>active?close():show()} onKeyDown={event=>{if(event.key==='ArrowDown'||event.key==='ArrowUp'){event.preventDefault();show(event.key==='ArrowUp')}else if(event.key==='Escape'){event.preventDefault();close(true)}}}><span>{selected||ready?currentName:text('chat.model.choose')}</span><span aria-hidden="true">⌄</span></button>
    <div id={menuId} role="listbox" aria-label={text(valueScopedToAccount?'chat.model.conversationLabel':'chat.model.nextLabel')} className="composer-model-menu" hidden={!active} style={position||undefined} onKeyDown={event=>{
      if(event.key==='Escape'){event.preventDefault();close(true);return}
      if(event.key==='Tab'){close();return}
      const buttons=options.current.filter((item):item is HTMLButtonElement=>!!item)
      const index=buttons.indexOf(document.activeElement as HTMLButtonElement)
      if((event.key==='Enter'||event.key===' ')&&index>=0){event.preventDefault();choose(choices[index].id);return}
      if(['ArrowDown','ArrowUp','Home','End'].includes(event.key)){
        event.preventDefault()
        const next=event.key==='Home'?0:event.key==='End'?buttons.length-1:(index+(event.key==='ArrowDown'?1:-1)+buttons.length)%buttons.length
        buttons[next]?.focus()
      }
    }}>
      {(unavailable||unresolved) && <p className="composer-model-detail">{statusDetail}</p>}
      {choices.map((item,index)=>{
        const checked = selected === item.id
        return <button key={item.id} ref={node=>{options.current[index]=node}} type="button" className="composer-model-option" role="option" aria-selected={checked} disabled={!ready||disabled} tabIndex={active&&checked?0:-1} data-model-id={item.id} onClick={()=>choose(item.id)}>
          <span className="composer-model-name">{item.name}{checked&&<span aria-hidden="true">✓</span>}</span>
        </button>
      })}
    </div>
  </div>
}
