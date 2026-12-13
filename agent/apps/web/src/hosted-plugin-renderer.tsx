import {localizationHost} from './localization/browser'
import {useHostedMessages} from './localization/useHostedMessages'
import {hostedError,withHostedMessage} from './localization/hosted-error.mjs'
import {useEffect, useRef, useState} from 'react'
import {getAccount, getToken} from './auth'
import {hostedPluginModuleUrl} from './hosted-plugin-module-url'

type DisplayHandle = {update(input: unknown): void; destroy(): void}

/** Pure display contract: the provider owns rendering; the data input stays serializable; optional services are read-only presentation. */
export function HostedPluginRenderer({pluginId, input}: {pluginId: string; input: unknown}) {
  const {t,resolve}=useHostedMessages()
  const element = useRef<HTMLDivElement>(null)
  const latest = useRef(input); latest.current = input
  const handle = useRef<DisplayHandle | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [retry, setRetry] = useState(0)
  const [loading, setLoading] = useState(false)
  const ownerNow = () => JSON.stringify([getToken(), getAccount()?.id, getAccount()?.tenant_id])
  const owner = ownerNow()
  useEffect(() => {
    let alive = true
    let localeResources:{destroy():void}|undefined
    let mountedHandle: DisplayHandle | null = null
    let mountElement: HTMLDivElement | null = null
    const controller = new AbortController(), token = getToken()
    const current = () => alive && !controller.signal.aborted && ownerNow() === owner
    const dispose = () => { const mounted = mountedHandle; mountedHandle = null; if (handle.current === mounted) handle.current = null; try { mounted?.destroy() } finally { mountElement?.remove(); mountElement = null; localeResources?.destroy(); localeResources=undefined } }
    const changed = () => { if (!current()) { alive = false; controller.abort(); dispose(); setError(hostedError('renderer.account')) } }
    setError(null); setLoading(true)
    window.addEventListener('storage', changed)
    void (async () => {
      try {
        if (!token || !/^[a-z][a-z0-9_-]{0,63}$/.test(pluginId)) throw hostedError('renderer.unavailable')
        const response = await fetch(`/api/v1/hosted-plugins/${encodeURIComponent(pluginId)}/identity`, {headers:{Authorization:'Bearer '+token},signal:controller.signal,cache:'no-store'})
        if (!current()) return
        if (!response.ok) throw hostedError('renderer.readFailed',{status:response.status})
        const body = await response.json()
        if (!current()) return
        const ui = body.ui || body.identity?.ui
        if (typeof ui?.summary !== 'string' || !/^[A-Za-z_$][\w$]*$/.test(ui.summary)) throw hostedError('renderer.undeclared')
        const ensureCurrent=()=>{if(!current())throw new DOMException('Display identity changed','AbortError')}
        if(ui.localization)localeResources=await localizationHost.acquireResources({pluginId,ui,signal:controller.signal,ensureCurrent,
          revalidate:async({signal})=>{ensureCurrent();const response=await fetch(`/api/v1/hosted-plugins/${encodeURIComponent(pluginId)}/identity`,{headers:{Authorization:'Bearer '+token},signal,cache:'no-store',redirect:'error'});ensureCurrent();if(!response.ok)throw Error('locale_publication_unavailable');const body=await response.json();ensureCurrent();return body.ui||body.identity?.ui},
        }).catch(()=>undefined)
        ensureCurrent()
        const capability=localizationHost.capability(ensureCurrent,controller.signal)
        const presentation=Object.freeze({ui:Object.freeze({localization:Object.freeze({t:capability.t,getLocale:capability.getLocale,getDirection:capability.getDirection,formatNumber:capability.formatNumber,subscribeLocale:capability.subscribeLocale})})})
        let url:string
        try{url=hostedPluginModuleUrl(pluginId,ui)}catch(cause){throw withHostedMessage(cause as Error,Object.prototype.hasOwnProperty.call(ui,'asset_revision')?'error.moduleVersion':'error.manifest')}
        const mod = await import(/* @vite-ignore */ url)
        if (!current() || !element.current) return
        if (typeof mod[ui.summary] !== 'function') throw hostedError('renderer.export')
        // Each lifetime owns a child, so a late provider can only alter its detached subtree.
        mountElement = element.current.ownerDocument.createElement('div')
        element.current.appendChild(mountElement)
        const mounted = await mod[ui.summary](mountElement, latest.current,presentation)
        if (!mounted || typeof mounted.update !== 'function' || typeof mounted.destroy !== 'function') { mounted?.destroy?.(); throw hostedError('renderer.lifecycle') }
        if (!current()) { mounted.destroy(); return }
        mountedHandle = mounted; handle.current = mounted
        // Input may advance while an asynchronous provider is mounting.
        mounted.update(latest.current)
      } catch (cause) {
        const wasCurrent=current()
        // A failed initial resource read can retain a recovery lease without a handle.
        // Fatal mount failure ends this lifetime; resource-only failure still recovers.
        controller.abort()
        window.removeEventListener('storage',changed)
        dispose()
        if (wasCurrent) {setError(cause);setLoading(false)}
      } finally { if (current()) setLoading(false) }
    })()
    return () => { alive = false; controller.abort(); window.removeEventListener('storage', changed); dispose() }
  }, [pluginId, owner, retry])
  useEffect(() => {
    try { handle.current?.update(input) }
    catch (cause) { setError(cause) }
  }, [input])
  return <div className="hosted-plugin-renderer">
    <div ref={element} hidden={!!error || loading} />
    {!error && <button type="button" className="btn sm" disabled={loading || ownerNow() !== owner} onClick={() => { if (!loading && ownerNow() === owner) { setLoading(true); setRetry(n => n + 1) } }}>{t('renderer.reload')}</button>}
    {!!error && <div role="alert" className="asset-notice asset-error">{resolve(error)} <button type="button" className="btn sm" onClick={()=>setRetry(n=>n+1)}>{t('renderer.retry')}</button></div>}
  </div>
}
