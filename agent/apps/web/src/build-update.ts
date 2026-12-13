import { useEffect, useState } from 'react'

declare global {
  const __DSH_BUILD_ID__: string
}

export type BuildManifest = {
  schemaVersion: 1
  buildId: string
  entryAsset: string
  assetBase?: string
}

export type BuildUpdateActivity = {
  recording: boolean
  uploading: boolean
  /** Conversation ids that own active uploads; empty/omitted means the source is unknown. */
  uploadingConversationIds?: string[]
  sending: boolean
  restoring: boolean
  queued: boolean
  pendingSelection: boolean
}

export type BuildUpdateDraftSnapshot = {
  accountKey: string
  conversationId: string | null
  project: string | null
  text: string
  fileRefs: { id: string; name: string; folder?: string }[]
  activity: BuildUpdateActivity
}

export const IDLE_BUILD_UPDATE_ACTIVITY: BuildUpdateActivity = {
  recording: false,
  uploading: false,
  uploadingConversationIds: [],
  sending: false,
  restoring: false,
  queued: false,
  pendingSelection: false,
}

const UPDATE_POLL_INTERVAL_MS = 60_000
const MANIFEST_FILE = 'build-manifest.json'

function parseBuildManifest(value: unknown): BuildManifest | null {
  if (!value || typeof value !== 'object') return null
  const manifest = value as Record<string, unknown>
  if (manifest.schemaVersion !== 1 || typeof manifest.buildId !== 'string' || !manifest.buildId.trim()) return null
  if (typeof manifest.entryAsset !== 'string' || !manifest.entryAsset.startsWith('assets/') || !manifest.entryAsset.endsWith('.js') || manifest.entryAsset.includes('\\')) return null
  if (manifest.entryAsset.split('/').some(part => part === '..' || part === '.')) return null
  if (manifest.assetBase !== undefined && (typeof manifest.assetBase !== 'string' || !/^[a-zA-Z0-9_-]{1,128}$/.test(manifest.buildId))) return null
  return { schemaVersion: 1, buildId: manifest.buildId, entryAsset: manifest.entryAsset,
    ...(manifest.assetBase === undefined ? {} : { assetBase: manifest.assetBase as string }) }
}

function hasMediaType(response: Response, expected: RegExp): boolean {
  return expected.test(response.headers.get('content-type') || '')
}

function moduleEntryScripts(html: string): string[] {
  const sources: string[] = []
  for (const [, attributes] of html.matchAll(/<script\b([^>]*)>/gi)) {
    const attribute = (name: string) => {
      const match = attributes.match(new RegExp(`(?:^|\\s)${name}\\s*=\\s*(?:"([^"]*)"|'([^']*)'|([^\\s>]+))`, 'i'))
      return match ? (match[1] ?? match[2] ?? match[3]) : null
    }
    if (attribute('type')?.toLowerCase() !== 'module') continue
    const source = attribute('src')
    if (source) sources.push(source)
  }
  return sources
}

export async function findAvailableBuild(
  currentBuildId: string,
  origin: string,
  baseUrl: string,
  fetcher: typeof fetch = fetch,
): Promise<BuildManifest | null> {
  if (!currentBuildId || !origin) return null
  try {
    // BASE_URL identifies this page's immutable assets; update discovery follows
    // the current shell, including after a rollback to an earlier build.
    const shellBase = baseUrl.replace(/web-builds\/[a-zA-Z0-9_-]{1,128}\/$/, '')
    const normalizedBase = shellBase.endsWith('/') ? shellBase : `${shellBase}/`
    const manifestUrl = new URL(`${normalizedBase}${MANIFEST_FILE}`, origin)
    if (manifestUrl.origin !== new URL(origin).origin) return null
    const response = await fetcher(manifestUrl.href, {
      cache: 'no-store',
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
    })
    if (!response.ok || !hasMediaType(response, /(?:^|\/)json(?:\s*;|$)|\+json(?:\s*;|$)/i)) return null
    if (response.url && new URL(response.url, manifestUrl).origin !== manifestUrl.origin) return null
    const manifest = parseBuildManifest(await response.json())
    if (!manifest || manifest.buildId === currentBuildId) return null

    const expectedAssetBase = `${new URL(normalizedBase, origin).pathname}web-builds/${manifest.buildId}/`
    if (manifest.assetBase !== undefined && manifest.assetBase !== expectedAssetBase) return null
    const assetUrl = new URL(manifest.entryAsset, manifest.assetBase === undefined ? manifestUrl : new URL(manifest.assetBase, origin))
    const basePath = new URL(normalizedBase, origin).pathname
    if (assetUrl.origin !== manifestUrl.origin || !assetUrl.pathname.startsWith(basePath)) return null

    const htmlResponse = await fetcher(new URL(normalizedBase, origin).href, {
      cache: 'no-store',
      credentials: 'same-origin',
      headers: { Accept: 'text/html' },
    })
    if (!htmlResponse.ok || !hasMediaType(htmlResponse, /text\/html/i)) return null
    if (htmlResponse.url && new URL(htmlResponse.url, manifestUrl).origin !== manifestUrl.origin) return null
    const htmlUrl = new URL(normalizedBase, origin)
    const referencesEntry = moduleEntryScripts(await htmlResponse.text()).some(source => {
      const sourceUrl = new URL(source, htmlUrl)
      return sourceUrl.origin === assetUrl.origin && sourceUrl.pathname === assetUrl.pathname && sourceUrl.search === assetUrl.search
    })
    if (!referencesEntry) return null

    const assetResponse = await fetcher(assetUrl.href, {
      cache: 'no-store',
      credentials: 'same-origin',
      headers: { Accept: 'text/javascript, application/javascript, */*;q=0.1' },
    })
    if (!assetResponse.ok || !hasMediaType(assetResponse, /(?:javascript|ecmascript)/i)) return null
    if (assetResponse.url && new URL(assetResponse.url, manifestUrl).origin !== manifestUrl.origin) return null
    const entrySource = await assetResponse.text()
    return entrySource.includes(manifest.buildId) ? manifest : null
  } catch {
    return null
  }
}

export type BuildUpdateBlockReason = 'draftPending' | 'recording' | 'uploading' | 'sending' | 'restoring' | 'queued' | 'pendingSelection'

export function buildUpdateBlockReason(activity: BuildUpdateActivity, snapshotReady: boolean): BuildUpdateBlockReason | null {
  if (!snapshotReady) return 'draftPending'
  if (activity.recording) return 'recording'
  if (activity.uploading) return 'uploading'
  if (activity.sending) return 'sending'
  if (activity.restoring) return 'restoring'
  if (activity.queued) return 'queued'
  if (activity.pendingSelection) return 'pendingSelection'
  return null
}

export function persistThenReload<T>(snapshot: T, persist: (value: T) => boolean, reload: () => void): boolean {
  if (!persist(snapshot)) return false
  reload()
  return true
}

export type BuildUpdateMonitorPort = {
  isVisible: () => boolean
  isOnline: () => boolean
  load: () => Promise<BuildManifest | null>
  publish: (candidate: BuildManifest | null) => void
  schedule: (callback: () => void, intervalMs: number) => number
  cancel: (timer: number) => void
  subscribeVisibility: (listener: () => void) => () => void
  subscribeConnection: (listener: () => void) => () => void
}

export function startBuildUpdateMonitor(port: BuildUpdateMonitorPort, dismissedBuildId: string | null = null): () => void {
  let disposed = false
  let checking = false
  let timer: number | null = null
  const check = async () => {
    if (disposed || !port.isVisible() || !port.isOnline() || checking) return
    checking = true
    try {
      const candidate = await port.load()
      if (!disposed) port.publish(candidate?.buildId === dismissedBuildId ? null : candidate)
    } catch {
      if (!disposed) port.publish(null)
    } finally {
      checking = false
    }
  }
  const syncPolling = () => {
    if (timer !== null) port.cancel(timer)
    timer = null
    if (!disposed && port.isVisible() && port.isOnline()) {
      void check()
      timer = port.schedule(() => { void check() }, UPDATE_POLL_INTERVAL_MS)
    }
  }
  const removeVisibilityListener = port.subscribeVisibility(syncPolling)
  const removeConnectionListener = port.subscribeConnection(syncPolling)
  syncPolling()
  return () => {
    disposed = true
    if (timer !== null) port.cancel(timer)
    timer = null
    removeVisibilityListener()
    removeConnectionListener()
  }
}

export function useBuildUpdateMonitor() {
  const [availableBuild, setAvailableBuild] = useState<BuildManifest | null>(null)
  const [dismissedBuildId, setDismissedBuildId] = useState<string | null>(null)

  useEffect(() => {
    if (!import.meta.env.PROD || typeof window === 'undefined') return
    return startBuildUpdateMonitor({
      isVisible: () => document.visibilityState === 'visible',
      isOnline: () => navigator.onLine,
      load: () => findAvailableBuild(
        __DSH_BUILD_ID__,
        window.location.origin,
        import.meta.env.BASE_URL,
        window.fetch.bind(window),
      ),
      publish: candidate => setAvailableBuild(candidate && candidate.buildId !== dismissedBuildId ? candidate : null),
      schedule: (callback, intervalMs) => window.setInterval(callback, intervalMs),
      cancel: timer => window.clearInterval(timer),
      subscribeVisibility: listener => {
        document.addEventListener('visibilitychange', listener)
        return () => document.removeEventListener('visibilitychange', listener)
      },
      subscribeConnection: listener => {
        window.addEventListener('online', listener)
        window.addEventListener('offline', listener)
        return () => {
          window.removeEventListener('online', listener)
          window.removeEventListener('offline', listener)
        }
      },
    }, dismissedBuildId)
  }, [dismissedBuildId])

  const dismissAvailableBuild = () => {
    if (!availableBuild) return
    setDismissedBuildId(availableBuild.buildId)
    setAvailableBuild(null)
  }

  return { availableBuild, dismissAvailableBuild }
}
