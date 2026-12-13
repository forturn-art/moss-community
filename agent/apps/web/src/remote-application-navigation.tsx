import type { useShellMessages } from './localization/useShellMessages'

/** Trusted deployment destinations; independent of plugin registration and runtime status. */
export interface RemoteApplication {
  readonly id: string
  readonly label: string
  readonly labelKey?: string
  readonly href: string
}

export const FDE_PLATFORM: RemoteApplication = Object.freeze({
  id: 'fde-platform',
  label: 'Moss FDE',
  labelKey: 'nav.centralServiceDesk',
  href: import.meta.env.VITE_MOSS_FDE_URL || '',
})

/** Configured by the host deployment; no account/session is forwarded. */
export function pluginMarketApplication(configured?: string, _hostname?: string): RemoteApplication {
  let href = ''
  if (configured?.trim()) {
    try {
      const target = new URL(configured.trim())
      if (['https:', 'http:'].includes(target.protocol) && !target.username && !target.password) href = target.href
    } catch { /* An invalid deployment value keeps the local default. */ }
  }
  return Object.freeze({ id: 'plugin-market', label: 'Moss Marketplace', labelKey: 'nav.pluginMarket', href })
}

export const PLUGIN_MARKET = pluginMarketApplication(
  import.meta.env.VITE_PLUGIN_MARKET_URL, typeof window === 'undefined' ? undefined : window.location?.hostname,
)

export const FDE_DEVELOPMENT_ASSETS_URL = FDE_PLATFORM.href ? new URL('/workspace/development-assets', FDE_PLATFORM.href).href : ''

export function fdeReplyFeedbackUrl(conversationId?: string | null, messageId?: string) {
  const reference = /^(?:[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$/
  if (!conversationId || !messageId || !reference.test(conversationId) || !reference.test(messageId)) return null
  if (!FDE_PLATFORM.href) return ''
  const target = new URL('/workspace/diagnostics', FDE_PLATFORM.href)
  target.hash = `reply=${conversationId}.${messageId}`
  return target.href
}

export function openFdeReplyDraft(
  conversationId: string | null | undefined, messageId: string | undefined,
  draft: { kind: 'downvote' | 'selection'; text: string; truncated?: boolean },
  currentAccount: () => boolean, browser = window,
) {
  const href = fdeReplyFeedbackUrl(conversationId, messageId)
  const limit = draft.kind === 'selection' ? 1000 : 4000
  if (!href || !draft.text.trim() || draft.text.length > limit || !currentAccount()) return false
  const target = browser.open(href, '_blank')
  if (!target) return false
  const origin = new URL(href).origin
  const stop = () => {
    browser.removeEventListener('message', ready)
    browser.clearTimeout(expiry)
  }
  const ready = (event: MessageEvent) => {
    if (event.origin !== origin || event.data?.type !== 'dsh:feedback-ready:v1') return
    // FDE's authenticated workspace hosts the report form in a same-origin frame.
    if (event.source !== target && (event.source as Window | null)?.parent !== target) return
    stop()
    if (!currentAccount()) return
    target.postMessage({ type: 'dsh:feedback-draft:v1', conversation_id: conversationId, message_id: messageId,
      kind: draft.kind, text: draft.text, ...(draft.truncated ? { truncated: true } : {}) }, origin)
  }
  const expiry = browser.setTimeout(stop, 5 * 60_000)
  browser.addEventListener('message', ready)
  return true
}

export function fdeInterfaceUrl({interface: name,providerId,providerKind}: import('./development-interface-navigation').DevelopmentInterfaceSummary) {
  if (!/^[\w.-]+$/.test(name)) return null
  const platform=providerKind==='platform_service'
  if (platform ? !/^platform:[\w.-]+$/.test(providerId) : !/^[\w.-]+$/.test(providerId)) return null
  const id=platform?'platform-sdk:'+name:'plugin:'+providerId+':'+name
  if(id.length>200)return null
  if (!FDE_DEVELOPMENT_ASSETS_URL) return null
  const target=new URL(FDE_DEVELOPMENT_ASSETS_URL)
  target.searchParams.set('interface_id',id)
  return target.href
}

export function RemoteApplicationLink({ application, translate }: {
  application: RemoteApplication
  translate?: ReturnType<typeof useShellMessages>
}) {
  if (!application.href) return null
  const label = application.labelKey && translate ? translate(application.labelKey) : application.label
  const description = translate?.('nav.opensInNewTab', { label }) || label
  return <a className="nav-item" href={application.href} target="_blank" rel="noopener noreferrer" title={description} aria-label={description} style={{ textDecoration: 'none' }}>
    <svg className="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d="M14 3h7v7M21 3l-11 11M10 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-5" />
    </svg>
    <span className="nav-label">{label}</span>
  </a>
}
