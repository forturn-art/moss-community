import { useEffect, useRef, useState } from 'react'
import { getAccount, getToken } from './auth'
import { hostedPluginModuleUrl } from './hosted-plugin-module-url'
import { createPluginUIContext } from './workbench-slot'
import {localizationHost} from './localization/browser'
import {hostedError} from './localization/hosted-error.mjs'
import {useHostedMessages} from './localization/useHostedMessages'
import type {LocalizedText} from '../../../packages/dsh-ui/messages.mjs'
import {registerSharing} from './localization/sharing.mjs'

export type ShareSubmitPayload = {recipients: string[]; note: string; request_id: string}
export type ShareSubmitResult = {ok: boolean; message?: LocalizedText; href?: string; linkLabel?: LocalizedText; error?: LocalizedText; [key: string]: unknown}
export type ShareResource = {kind: string; provider: string; id: string; version: string}
export type ShareOptions = {resource?: ShareResource; title?: string; body?: string; attachments?: {file_id: string; name?: string}[]; heading?: LocalizedText; description?: LocalizedText; noteLabel?: LocalizedText; submitLabel?: LocalizedText; allowAttachments?: boolean; onSubmit?: (payload: ShareSubmitPayload) => Promise<ShareSubmitResult>; onDone?: (result?: unknown) => void; onClose?: () => void}

// Public platform.ui.share.v1: discover a declared provider, never select by plugin name.
export async function openPluginShare(options: ShareOptions, signal: AbortSignal) {
  const token = getToken(), controller = new AbortController()
  const ownerNow=()=>JSON.stringify([getToken(),getAccount()?.id,getAccount()?.tenant_id]),owner=ownerNow()
  let closed = false
  const current = () => { if (closed || signal.aborted || controller.signal.aborted || owner !== ownerNow()) throw hostedError('share.closed') }
  let handle: {destroy?: () => void} | undefined
  let localeResources:{destroy():void}|undefined
  let stopSharing:(()=>void)|undefined
  const dispose = () => { if (closed) return; closed = true; controller.abort();try{handle?.destroy?.()}finally{localeResources?.destroy();localeResources=undefined;stopSharing?.();stopSharing=undefined}window.removeEventListener('storage', identityChanged); signal.removeEventListener('abort', dispose) }
  signal.addEventListener('abort', dispose, {once:true})
  const identityChanged = () => { if (owner !== ownerNow()) dispose() }
  window.addEventListener('storage', identityChanged)

  try {
    current()
    const refreshSharing=()=>{try{current();void registerSharing(localizationHost.client,localizationHost.client.getLocale().effective_locale).catch(()=>{})}catch{/* Closed or replaced identity owns no further display work. */}}
    const visible=()=>{if(document.visibilityState==='visible')refreshSharing()}
    const unsubscribe=localizationHost.client.subscribeLocale(refreshSharing)
    window.addEventListener('focus',refreshSharing);document.addEventListener('visibilitychange',visible)
    stopSharing=()=>{unsubscribe();window.removeEventListener('focus',refreshSharing);document.removeEventListener('visibilitychange',visible)}
    await registerSharing(localizationHost.client,localizationHost.client.getLocale().effective_locale).catch(()=>{})
    current()
    const context = createPluginUIContext('', null, controller, current, token)
    const declarations = await context.request('/me/ui-actions')
    current()
    const providers = (declarations.actions || []).filter((a: any) => a.type === 'share')
    if (providers.length === 0) throw hostedError('share.unavailable')
    if (providers.length !== 1) throw hostedError('share.multiple')
    const provider = providers[0]
    if (!/^[\w-]+$/.test(provider.plugin_id) || !/^assets\/[\w.-]+\.js$/.test(provider.ui_module) || !/^[A-Za-z_$][\w$]*$/.test(provider.view)) throw hostedError('share.invalid')
    const identityBody = await context.request(`/hosted-plugins/${encodeURIComponent(provider.plugin_id)}/identity`)
    current()
    const ui=identityBody.ui||identityBody.identity?.ui||{}
    if(ui.localization)localeResources=await localizationHost.acquireResources({pluginId:provider.plugin_id,ui,signal:controller.signal,ensureCurrent:current,
      revalidate:async({signal})=>{current();const response=await fetch(`/api/v1/hosted-plugins/${encodeURIComponent(provider.plugin_id)}/identity`,{headers:{Authorization:'Bearer '+token},signal,cache:'no-store',redirect:'error'});current();if(!response.ok)throw Error('locale_publication_unavailable');const next=await response.json();current();return next.ui||next.identity?.ui},
    }).catch(()=>undefined)
    current()
    const url = hostedPluginModuleUrl(provider.plugin_id, {...ui, module:provider.ui_module})
    const mod: any = await import(/* @vite-ignore */ url)
    current()
    if (typeof mod[provider.view] !== 'function') throw hostedError('share.export')
    handle = await mod[provider.view](createPluginUIContext(provider.plugin_id, identityBody.identity || identityBody, controller, current, token), {...options,onClose:()=>{if(closed)return;const restore = !signal.aborted && owner === ownerNow();dispose();if(restore) options.onClose?.()}})
    if (closed) { handle?.destroy?.(); handle = undefined }
    current()
    return {destroy: dispose}
  } catch (error) { dispose(); window.removeEventListener('storage', identityChanged); throw error }
}

export function ShareButton({options, label, className='btn sm'}: {options: ShareOptions; label?: string; className?: string}) {
  const {t,resolve}=useHostedMessages()
  const [busy,setBusy] = useState(false), [error,setError] = useState<unknown>('')
  const active = useRef<AbortController | null>(null)
  useEffect(() => () => active.current?.abort(), [])
  const open = async (origin: HTMLButtonElement) => {
    if (busy) return
    active.current?.abort(); const controller = new AbortController(); active.current = controller
    setBusy(true); setError('')
    try { await openPluginShare({...options,onClose:()=>{if(origin.isConnected) origin.focus({preventScroll:true});options.onClose?.()}}, controller.signal) }
    catch(e) { if (!controller.signal.aborted) setError(e) }
    finally { if (!controller.signal.aborted) setBusy(false) }
  }
  return <span><button type="button" className={className} aria-busy={busy} disabled={busy} onClick={e=>{e.stopPropagation();void open(e.currentTarget)}}>{label??t('share.action')}</button>{Boolean(error) && <span role="alert" className="muted">{resolve(error)}</span>}</span>
}
