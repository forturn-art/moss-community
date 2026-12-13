import {useEffect} from 'react'
import {getAccount,getToken} from '../auth'
import {jfetch} from '../view-request'
import {localizationHost} from './browser'

export function localizationIdentity() {
 const token=getToken(),account=getAccount()
 return token&&account?.id&&account?.tenant_id?JSON.stringify([token,account.tenant_id,account.id]):''
}

/** Shared text-only leases. Caller supplies only authorized descriptor owners. */
export function usePluginTextResources(owners:Iterable<string>,enabled=true) {
 const signature=JSON.stringify([...new Set(owners)].sort()),owner=enabled?localizationIdentity():''
  useEffect(() => {
    if (!owner) return
    let disposed = false
    const entries = (JSON.parse(signature) as string[]).map(pluginId => ({pluginId, pending: false,
      controller: null as AbortController | null, handle: null as {destroy(): void} | null}))
    async function acquire(entry: typeof entries[number]) {
      if (disposed || entry.pending || entry.handle) return
      entry.pending = true
      const controller = new AbortController(); entry.controller = controller
      const ensureCurrent = () => {
        if (disposed || controller.signal.aborted || localizationIdentity() !== owner) throw new DOMException('Navigation identity changed', 'AbortError')
      }
      const readPublication = async ({signal}: {signal: AbortSignal}) => {
        ensureCurrent()
        const value = await jfetch('/api/v1/hosted-plugins/' + encodeURIComponent(entry.pluginId) + '/localization/identity',
          {signal, cache: 'no-store', redirect: 'error', credentials: 'same-origin'})
        ensureCurrent(); return value
      }
      try {
        const ui = await readPublication({signal: AbortSignal.any([controller.signal, AbortSignal.timeout(10_000)])})
        const handle = await localizationHost.acquireResources({pluginId: entry.pluginId, ui, signal: controller.signal,
          ensureCurrent, revalidate: readPublication})
        ensureCurrent(); entry.handle = handle
      } catch {
        // Abort also releases a loader lease whose initial resource read failed.
        controller.abort()
      } finally {entry.pending = false}
    }
    const retry = () => {for (const entry of entries) void acquire(entry)}
    const visible = () => {if (document.visibilityState === 'visible') retry()}
    retry(); window.addEventListener('focus', retry); window.addEventListener('dsh:plugin-state-changed', retry)
    document.addEventListener('visibilitychange', visible)
    return () => {
      disposed = true; window.removeEventListener('focus', retry); window.removeEventListener('dsh:plugin-state-changed', retry)
      document.removeEventListener('visibilitychange', visible)
      for (const entry of entries) {entry.controller?.abort(); entry.handle?.destroy()}
    }
  }, [signature, owner])
}
