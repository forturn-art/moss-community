import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import {createNotificationFeedback} from './notification-feedback'
import { getAccount, getToken } from './auth'
import { hostedPluginModuleUrl } from './hosted-plugin-module-url'
import {PLUGIN_DISPLAY_CHANGED} from './plugin-display'
import {useResourcePicker} from './plugin-resource-picker'

// maintenance：让 header slot（铃铛等原生 JS 插件）也能用平台已有的
// 个人空间文件选择器，不再各自造弹窗。选择器 UI 只有 resource_library 一份。
// 模块级桥：WorkbenchHeaderConsumer 用 hook 拿到的 open 注册进来，
// createPluginUIContext 造 ctx 时把 ui.selectResource 挂上。
type SelectResource = (options: unknown) => Promise<unknown>
let resourcePickerOpen: SelectResource | null = null
const HostedPluginSurfaceLazy = lazy(() => import('./hosted-plugin-surface'))
function pickerProviderRender(provider: string, context: Record<string, unknown>, onChange: (value: Record<string, unknown>) => void, onUnavailable: () => void) {
  return <Suspense fallback={null}><HostedPluginSurfaceLazy pluginId={provider} view="front" embedded initialContext={context} onContextChange={onChange} onUnavailable={onUnavailable} draftScope="resource-picker" /></Suspense>
}
import {localizationHost} from './localization/browser'
import {hostedError,withHostedMessage} from './localization/hosted-error.mjs'
import {useHostedMessages} from './localization/useHostedMessages'
import {attachMessageDescriptor} from '../../../packages/dsh-ui/messages.mjs'

export type WorkbenchSlotDecl = {
  plugin_id: string
  type: 'header' | 'required' | 'summary' | 'optional'
  title: string
  priority: number
  view: string
  ui_module: string
  selection?: 'workbench'
  replaces_front?: boolean
}

const API = '/api/v1'
const uiOwner = () => JSON.stringify([getToken(),getAccount()?.id,getAccount()?.tenant_id])

function downloadName(disposition: string | null, path: string): string {
  let name = ''
  const encoded = disposition?.match(/filename\*\s*=\s*UTF-8''([^;]+)/i)
  if (encoded) { try { name = decodeURIComponent(encoded[1].trim()) } catch { /* use ordinary filename */ } }
  if (!name) {
    const plain = disposition?.match(/(?:^|;)\s*filename\s*=\s*(?:"([^"\r\n]*)"|([^;\r\n]+))/i)
    name = (plain?.[1] || plain?.[2] || '').trim()
  }
  if (!name) {
    const last = path.split(/[?#]/)[0].split('/').pop() || ''
    try { name = last === 'download' ? 'file' : decodeURIComponent(last) } catch { name = 'file' }
  }
  name = name.split(/[\\/]/).pop()?.replace(/[\x00-\x1f\x7f]/g, '').trim() || ''
  return !name || name === '.' || name === '..' ? 'file' : name
}

export function createPluginUIContext(pluginId: string, identity: Record<string, unknown> | null, controller: AbortController, ensureCurrent: () => void, token = getToken()) {
        const request = async (path: string, init?: RequestInit, asBlob = false) => {
          ensureCurrent()
          const headers = new Headers(init?.headers)
          headers.set('Authorization', 'Bearer ' + token)
          const res = await fetch(API + path, { ...init, headers, signal: controller.signal })
          ensureCurrent()
          if (!res.ok) throw Object.assign(hostedError('slot.requestFailed',{status:res.status},`请求失败（${res.status}）`),{status:res.status,httpStatus:res.status})
          const result = asBlob ? await res.blob() : await res.json()
          ensureCurrent()
          return result
        }
        const download = async (path: string) => {
          ensureCurrent()
          const res = await fetch(API + path, { headers: { Authorization: 'Bearer ' + token }, signal: controller.signal })
          ensureCurrent()
          if (!res.ok) throw Object.assign(hostedError('slot.downloadFailed',{status:res.status},`下载失败（${res.status}）`),{status:res.status,httpStatus:res.status})
          const blob = await res.blob()
          ensureCurrent()
          const url = URL.createObjectURL(blob)
          const a = document.createElement('a')
          a.href = url
          a.download = downloadName(res.headers.get('Content-Disposition'), path)
          document.body.appendChild(a)
          try { a.click() } finally {
            a.remove()
            setTimeout(() => URL.revokeObjectURL(url), 1000)
          }
        }
        const call = async (operation: string, payload: any) => {
          ensureCurrent()
          const res = await fetch(`${API}/hosted-plugins/${encodeURIComponent(pluginId)}/${operation}`, {
            method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
            body: JSON.stringify(payload), signal: controller.signal,
          })
          const body = await res.json()
          ensureCurrent()
          if (!res.ok) {
            const failure=attachMessageDescriptor(Object.assign(new Error(typeof body?.detail === 'string' ? body.detail : `请求失败（HTTP ${res.status}）`),{status:res.status,httpStatus:res.status}),body,{expectedNamespace:pluginId})
            throw typeof body?.detail==='string'?failure:withHostedMessage(failure,'slot.callFailed',{status:res.status})
          }
          return body
        }
  const selectResource = async (options: unknown) => {
    ensureCurrent()
    if (!resourcePickerOpen) throw hostedError('renderer.resourceUnavailable')
    const result = await resourcePickerOpen(options)
    ensureCurrent()
    return result
  }
  // 与 hosted-plugin-surface 的 ctx 形状一致：ui 为顶层字段，供 ctx.ui.selectResource 调用。
  // 不额外挂 client，避免影响按 ctx.client?.invoke 判断调用链的既有插件。
  return {pluginId, identity, request, call, download, notify:createNotificationFeedback(identity,ensureCurrent,controller.signal), blob: (path: string) => request(path, undefined, true), ui: {selectResource, localization:localizationHost.capability(ensureCurrent,controller.signal)}, isCurrent:()=>{try{ensureCurrent();return !controller.signal.aborted}catch{return false}} }
}

// The board and its declared slots share the same captured account and request generation.
export function useWorkbenchSlots() {
  const {resolve}=useHostedMessages()
  const ownerNow = () => JSON.stringify([getToken(), getAccount()?.id, getAccount()?.tenant_id])
  const owner = ownerNow()
  const [state, setState] = useState<{owner: string; slots: WorkbenchSlotDecl[]; error: unknown}>({owner:'', slots:[], error:''})
  const reload = useRef<() => void>(() => {})
  const [refreshKey,setRefreshKey] = useState(0)
  useEffect(() => {
    let alive = true, generation = 0, controller: AbortController | null = null
    const token = getToken(), account = getAccount()
    const load = async () => {
      const n = ++generation
      controller?.abort()
      const request = new AbortController(); controller = request
      const current = () => alive && n === generation && !request.signal.aborted && ownerNow() === owner
      if (!current() || !token || !account) { if (alive) setState({owner:'', slots:[], error:''}); return }
      setState({owner, slots:[], error:''})
      try {
        const response = await fetch('/api/v1/me/workbench-slots', {headers:{Authorization:'Bearer ' + token}, signal:request.signal, cache:'no-store'})
        if (!current()) return
        if (!response.ok) throw hostedError('slot.catalogFailed',{status:response.status},`挂载入口读取失败（${response.status}）`)
        const body = await response.json()
        if (!current()) return
        if (!Array.isArray(body?.slots) || body.account_id !== account.id || body.tenant_id !== account.tenant_id) throw hostedError('slot.catalogInvalid')
        setState({owner, slots:body.slots, error:''})
      } catch (error) {
        if (current()) setState({owner, slots:[], error:error instanceof Error ? error : hostedError('slot.catalogUnavailable')})
      }
    }
    reload.current = () => { void load() }
    const refresh = () => { setRefreshKey(n=>n+1); void load() }
    void load()
    window.addEventListener('dsh:open-board', refresh)
    window.addEventListener(PLUGIN_DISPLAY_CHANGED, refresh)
    window.addEventListener('storage', refresh)
    return () => {
      alive = false; generation++; controller?.abort(); reload.current = () => {}
      window.removeEventListener('dsh:open-board', refresh)
      window.removeEventListener(PLUGIN_DISPLAY_CHANGED, refresh)
      window.removeEventListener('storage', refresh)
    }
  }, [owner])
  return {slots:state.owner === owner ? state.slots : [], error:state.owner === owner && state.error ? resolve(state.error) : '', reload:() => reload.current(),refreshKey}
}

export function headerWorkbenchSlots(slots: WorkbenchSlotDecl[]) {
  const seen = new Set<string>()
  return slots.filter(slot => {
    if (slot.type !== 'header') return false
    const key = JSON.stringify([slot.plugin_id, slot.type, slot.view])
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

export function WorkbenchHeaderConsumer({ identity }: { identity: object | null }) {
  const {t}=useHostedMessages()
  const {slots, error, reload} = useWorkbenchSlots()
  const headerSlots = headerWorkbenchSlots(slots)
  // maintenance：header slot 共享同一个个人空间选择器（浮层只渲染一次）
  const picker = useResourcePicker()
  // 每次调用给一个独立的、不会被 StrictMode 挂载/卸载循环提前 abort 的 signal；
  // useResourcePicker 自己负责在页面离开时结束会话。模块级桥同步注册，保证插件
  // 首次挂载 ctx 时就带着 ui.selectResource。
  resourcePickerOpen = options => picker.open(options, new AbortController().signal)
  useEffect(() => () => { resourcePickerOpen = null }, [])
  return <div className="workbench-header-consumer">
    {headerSlots.map(slot => <WorkbenchSlot key={JSON.stringify([slot.plugin_id, slot.type, slot.view])} slot={slot} identity={identity as Record<string, unknown> | null} onRetry={reload} />)}
    {picker.render(pickerProviderRender)}
    {error && <div className="workbench-header-error" role="alert"><span>{error}</span><button type="button" className="btn sm" onClick={reload}>{t('renderer.retry')}</button></div>}
  </div>
}

export function WorkbenchSlot({ slot, identity, onRetry, onOpen }: { slot: WorkbenchSlotDecl; identity: Record<string, unknown> | null; onRetry?: () => void; onOpen?: (pluginId:string,initialContext?:Record<string,unknown>)=>void }) {
  const ref = useRef<HTMLDivElement>(null)
  const openRef = useRef(onOpen); openRef.current = onOpen
  const {t,resolve}=useHostedMessages()
  const [error, setError] = useState<unknown>('')
  const [retryAttempt, setRetryAttempt] = useState(0)
  const identityKey = JSON.stringify(identity)
  useEffect(() => {
    let alive = true
    let destroyed: (() => void) | { destroy?: () => void } | null = null
    let mountElement: HTMLDivElement | null = null
    const controller = new AbortController()
    const token = getToken(), owner=uiOwner()
    let invalidated=false,localeResources:{destroy():void}|undefined
    const current=()=>alive&&!invalidated&&!controller.signal.aborted&&owner===uiOwner()
    const ensureCurrent = () => { if (!current()) throw hostedError('slot.closed') }
    const cleanup = () => { const handle = destroyed; destroyed = null; try { if (typeof handle === 'function') handle(); else handle?.destroy?.() } finally { mountElement?.remove(); mountElement = null;localeResources?.destroy();localeResources=undefined } }
    const identityChanged=()=>{if(owner!==uiOwner()){invalidated=true;controller.abort();cleanup();window.removeEventListener('storage',identityChanged);if(alive)setError(hostedError('slot.closed'))}}
    window.addEventListener('storage',identityChanged)
    setError('')
    const mount = async () => {
      try {
        const context = createPluginUIContext(slot.plugin_id, identity, controller, ensureCurrent, token)
        const body = await context.request(`/hosted-plugins/${encodeURIComponent(slot.plugin_id)}/identity`)
        ensureCurrent()
        const ui=body.ui||body.identity?.ui||{}
        if(ui.localization)localeResources=await localizationHost.acquireResources({pluginId:slot.plugin_id,ui,signal:controller.signal,ensureCurrent,
          revalidate:async({signal})=>{ensureCurrent();const response=await fetch(`${API}/hosted-plugins/${encodeURIComponent(slot.plugin_id)}/identity`,{headers:{Authorization:'Bearer '+token},signal,cache:'no-store',redirect:'error'});ensureCurrent();if(!response.ok)throw Error('locale_publication_unavailable');const next=await response.json();ensureCurrent();return next.ui||next.identity?.ui},
        }).catch(()=>undefined)
        ensureCurrent()
        const url = hostedPluginModuleUrl(slot.plugin_id, {...ui, module:slot.ui_module})
        const mod: any = await import(/* @vite-ignore */ url)
        ensureCurrent()
        const fn = mod[slot.view]
        if (typeof fn !== 'function') throw hostedError('slot.export')
        if (!ref.current) return
        mountElement = ref.current.ownerDocument.createElement('div')
        ref.current.appendChild(mountElement)
        destroyed = await fn(mountElement, { ...createPluginUIContext(slot.plugin_id, identity, controller, ensureCurrent, token), workbench: { interface: 'platform.workbench.slot.v1', version: 1, type: slot.type, open:(initialContext?:Record<string,unknown>)=>{ensureCurrent();if(openRef.current)openRef.current(slot.plugin_id,initialContext);else window.dispatchEvent(new CustomEvent('dsh:open-tool',{detail:slot.plugin_id}))} } })
        ensureCurrent()
      } catch (e) {
        const wasCurrent=current()
        controller.abort();window.removeEventListener('storage',identityChanged);cleanup()
        if (wasCurrent) setError(e)
      }
    }
    void mount()
    return () => { alive = false; controller.abort();window.removeEventListener('storage',identityChanged);cleanup() }
  }, [slot.plugin_id, slot.type, slot.view, slot.ui_module, identityKey, retryAttempt])
  if (error) return <div className="workbench-slot-error" role="alert"><span>{slot.title} · {resolve(error)}</span><button type="button" className="btn sm" onClick={() => {
    setError('')
    setRetryAttempt(value => value + 1)
    if (onRetry) onRetry()
    else window.dispatchEvent(new Event(PLUGIN_DISPLAY_CHANGED))
  }}>{t('renderer.retry')}</button></div>
  return <div ref={ref} className={`workbench-slot workbench-slot-${slot.type}`} style={{ minWidth: 0, width: slot.type === 'header' ? 'auto' : '100%' }} />
}


/** Public DOM adapter for an owner composing declared UI. Event data is never authority.
 * Target URLs/exports are resolved only from trusted host responses and rendered by
 * existing versioned surfaces. No private plugin module is imported by an owner.
 */
// Only the shell's real hosted mount wrappers register contexts. CSS names are not authority.
const declaredUiOwners=new WeakMap<HTMLElement,{owner:string}>()
export function registerDeclaredUiMountOwner(element:HTMLElement,owner:()=>string){
 const context={owner:owner()};if(!context.owner)throw Error('trusted_ui_identity_required');declaredUiOwners.set(element,context)
 let active=true;return()=>{if(!active)return;active=false;if(declaredUiOwners.get(element)===context)declaredUiOwners.delete(element)}
}
function declaredUiOwner(element:HTMLElement){let parent:HTMLElement|null=element;while(parent){const context=declaredUiOwners.get(parent);if(context)return context;parent=parent.parentElement}return undefined}
export function registerDeclaredUiMountRequests(root:Document|HTMLElement, options:{
 owner:()=>string;
 request:(path:string,signal:AbortSignal)=>Promise<any>;
 render:(container:HTMLElement,target:any,detail:any)=>{destroy:()=>void;setBackLabel?:(text:string)=>void};
}){
 let alive=true;let generation=0;
 const entries=new Map<HTMLElement,{generation:number;owner:string;controller:AbortController;handle?:{destroy:()=>void;setBackLabel?:(text:string)=>void};destroy:()=>void}>()
 const validId=(value:unknown)=>typeof value==='string'&&/^[a-z][a-z0-9_-]{0,63}$/.test(value)
 const handler=(event:Event)=>{
  const detail=(event as CustomEvent).detail,element=detail?.container
  const context=element instanceof HTMLElement?declaredUiOwner(element):undefined
  if(!alive||!detail||!(element instanceof HTMLElement)||event.target!==element||!element.isConnected
    ||!context||context.owner!==options.owner()||!root.contains(element)
    ||typeof detail.resolve!=='function'||typeof detail.reject!=='function')return
  event.preventDefault()
  const owner=options.owner(),controller=new AbortController(),stamp=++generation
  if(!owner){detail.reject(Error('trusted_ui_identity_required'));return}
  entries.get(element)?.destroy()
  const entry={generation:stamp,owner,controller,handle:undefined as {destroy:()=>void;setBackLabel?:(text:string)=>void}|undefined,
   destroy(){if(controller.signal.aborted)return;controller.abort();entry.handle?.destroy();if(entries.get(element)===entry)entries.delete(element)}}
  entries.set(element,entry)
  const check=()=>{if(!alive||controller.signal.aborted||!element.isConnected||options.owner()!==owner||declaredUiOwner(element)!==context||entries.get(element)!==entry)throw Error('declared_ui_owner_or_generation_changed')}
  void(async()=>{
   try{
    check();let target:any
    if(detail.kind==='slot'){
     const projection=await options.request('/me/workbench-slots',controller.signal);check()
     if(!Array.isArray(projection?.slots))throw Error('declared_slot_projection_unavailable')
     const matches=projection.slots.filter((slot:any)=>JSON.stringify([slot.plugin_id,slot.type,slot.view])===detail.slot_key)
     if(matches.length!==1||!validId(matches[0].plugin_id))throw Error('declared_slot_unavailable')
     target={kind:'slot',slot:matches[0]}
    }else if(detail.kind==='front'){
     if(typeof detail.asset_id!=='string'||detail.asset_id.length>220)throw Error('invalid_asset_reference')
     const projection=await options.request('/workbench?catalog=true',controller.signal);check()
     if(!Array.isArray(projection))throw Error('front_asset_projection_unavailable')
     const matches=projection.filter((asset:any)=>asset.id===detail.asset_id&&asset.front_available===true)
     if(matches.length!==1||!validId(matches[0].front_key))throw Error('declared_front_unavailable')
     target={kind:'front',pluginId:matches[0].front_key,resourceId:matches[0].resource_id}
    }else if(detail.kind==='builtin'&&detail.target==='tasks'){
     const tasks=await options.request('/tasks',controller.signal);check()
     if(!Array.isArray(tasks))throw Error('platform_tasks_unavailable')
     if(detail.task_id!==undefined&&(typeof detail.task_id!=='string'||!tasks.some((task:any)=>task.id===detail.task_id)))throw Error('task_reference_unavailable')
     target={kind:'builtin',target:'tasks',taskId:detail.task_id}
    }else throw Error('undeclared_ui_target')
    check();entry.handle=options.render(element,target,detail);check()
    detail.resolve({destroy:entry.destroy,setBackLabel(text:string){
     check()
     if(typeof text!=='string')throw Error('invalid_declared_ui_back_label')
     if(target.kind!=='front'||typeof entry.handle?.setBackLabel!=='function')return false
     entry.handle.setBackLabel(text.slice(0,80));check();return true
    }})
   }catch(error){entry.destroy();detail.reject(error)}
  })()
 }
 root.addEventListener('dsh:mount-declared-ui',handler)
 const observer=new MutationObserver(()=>{for(const[element,entry]of entries)if(!element.isConnected||options.owner()!==entry.owner||declaredUiOwner(element)?.owner!==entry.owner)entry.destroy()})
 observer.observe(root,{childList:true,subtree:true})
 return()=>{if(!alive)return;alive=false;root.removeEventListener('dsh:mount-declared-ui',handler);observer.disconnect();for(const entry of [...entries.values()])entry.destroy()}
}
