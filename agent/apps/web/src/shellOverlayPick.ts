/** Generic shell.overlay pick helpers — no plugin-specific branches. */
import type { ShellOverlaySelection } from './shellOverlayContext'

export type ShellAnchor = {
  anchorType: string
  anchorId?: string
  label: string
  cssPath?: string
  dataAttrs?: Record<string, string>
  role?: string
  textSnippet?: string
  view?: string
  source?: { conversation_id?: string; message_id?: string; run_id?: string }
  selection?: ShellOverlaySelection
}

const OVERLAY_ROOT = 'shell-overlay-root'

export function isOverlayChrome(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false
  return Boolean(target.closest(`.${OVERLAY_ROOT}`))
}

function escCss(value: string): string {
  try { return CSS.escape(value) } catch { return value.replace(/[^a-zA-Z0-9_-]/g, '\\$&') }
}

export function cssPathFor(el: Element, maxDepth = 6, includeIdentifiers = true): string {
  const parts: string[] = []
  let cur: Element | null = el
  let depth = 0
  while (cur && cur.nodeType === 1 && depth < maxDepth && cur !== document.body && cur !== document.documentElement) {
    let part = cur.tagName.toLowerCase()
    const id = includeIdentifiers ? cur.getAttribute('id') : null
    if (id) {
      parts.unshift(`${part}#${escCss(id)}`)
      break
    }
    const testId = includeIdentifiers ? cur.getAttribute('data-testid') : null
    if (testId) {
      parts.unshift(`${part}[data-testid="${escCss(testId)}"]`)
      break
    }
    const parentEl: Element | null = cur.parentElement
    if (parentEl) {
      const siblings = Array.from(parentEl.children).filter((c): c is Element => c.tagName === cur!.tagName)
      if (siblings.length > 1) {
        const idx = siblings.indexOf(cur) + 1
        part += `:nth-of-type(${idx})`
      }
    }
    parts.unshift(part)
    cur = parentEl
    depth += 1
  }
  return parts.join(' > ')
}

export function collectDataAttrs(el: Element): Record<string, string> {
  const out: Record<string, string> = {}
  for (const attr of Array.from(el.attributes)) {
    if (attr.name.startsWith('data-') && attr.name !== 'data-testid') {
      out[attr.name] = attr.value.slice(0, 120)
    }
  }
  return out
}

export function inferAnchorType(el: Element): string {
  const tag = el.tagName.toLowerCase()
  const role = el.getAttribute('role') || ''
  if (tag === 'input' || tag === 'textarea' || tag === 'select') return 'field'
  if (tag === 'button' || role === 'button') return 'control'
  if (tag === 'a') return 'control'
  if (tag === 'li' || role === 'listitem') return 'step'
  if (tag === 'td' || tag === 'th') return 'amount_row'
  if (role === 'dialog' || tag === 'dialog') return 'message'
  return 'control'
}

function renderedText(el: Element): string {
  if (typeof HTMLElement === 'undefined' || !(el instanceof HTMLElement)) return ''
  return typeof el.innerText === 'string' ? el.innerText.trim().replace(/\s+/g, ' ') : ''
}

export function makeAnchor(
  el: Element, view?: string, source?: ShellAnchor['source'], options: { safeSelection?: boolean } = {},
): ShellAnchor {
  const visibleText = options.safeSelection ? '' : renderedText(el)
  const label = options.safeSelection ? el.tagName.toLowerCase() :
    (el.getAttribute('aria-label') || el.getAttribute('title') || el.getAttribute('name') || visibleText.slice(0, 80) || el.tagName.toLowerCase())
  const anchorId = options.safeSelection ? undefined :
    el.getAttribute('data-anchor-id') || el.getAttribute('data-id') || el.getAttribute('id') || undefined
  return {
    anchorType: inferAnchorType(el),
    anchorId: anchorId || undefined,
    label,
    cssPath: cssPathFor(el, 6, !options.safeSelection),
    dataAttrs: options.safeSelection ? undefined : collectDataAttrs(el),
    role: options.safeSelection ? undefined : el.getAttribute('role') || undefined,
    textSnippet: options.safeSelection ? undefined : visibleText.slice(0, 160) || undefined,
    view,
    source,
  }
}

export type OverlayPluginDeclaration = {
  pluginType: string
  overlay: string
  module: string
  purposes: string[]
  purposeDeclared: boolean
}

function safeModulePath(value: unknown): string | undefined {
  if (typeof value !== 'string') return undefined
  const path = value.trim().replace(/^\.\//, '')
  if (!path || path.includes('..') || path.startsWith('/') || !/^[\w.-]+(?:\/[\w.-]+)*\.js$/.test(path)) return undefined
  return path.startsWith('assets/') ? path : path.startsWith('dist/') ? `assets/${path.slice(5)}` : `assets/${path}`
}

function slotDeclaration(value: unknown, parentModule: unknown, fallbackPurposes?: unknown): { overlay?: string; module?: string; purposes: string[]; purposeDeclared: boolean } | null {
  if (typeof value === 'string') return { overlay: value, module: safeModulePath(parentModule), purposes: [], purposeDeclared: false }
  if (!value || typeof value !== 'object') return null
  const row = value as Record<string, unknown>
  const slot = String(row.slot || row.name || row.id || '').toLowerCase().replace(/[_-]/g, '.')
  if (slot && slot !== 'overlay' && slot !== 'shell.overlay') return null
  const overlay = row.export || row.mount || row.entry || row.component || row.function
  const purposeDeclared = row.purposes !== undefined || row.purpose !== undefined || fallbackPurposes !== undefined
  const rawPurposes = row.purposes ?? row.purpose ?? fallbackPurposes
  const purposes = (Array.isArray(rawPurposes) ? rawPurposes : typeof rawPurposes === 'string' ? [rawPurposes] : [])
    .filter((purpose): purpose is string => typeof purpose === 'string' && /^[a-z][a-z0-9._-]{0,63}$/i.test(purpose))
  return {
    overlay: typeof overlay === 'string' ? overlay : undefined,
    module: safeModulePath(row.module) || safeModulePath(parentModule),
    purposes,
    purposeDeclared,
  }
}

/** Discover a generic overlay slot, while keeping the old ui.overlay declarations loadable. */
export function selectOverlayPlugins(discovered: any[]): OverlayPluginDeclaration[] {
  const rows: OverlayPluginDeclaration[] = []
  for (const meta of discovered || []) {
    const pluginType = meta.plugin_type || meta.id || meta.name
    if (!pluginType || typeof pluginType !== 'string') continue
    const hostingUi = meta.hosting?.ui || {}
    const topUi = meta.ui || {}
    const parentModule = hostingUi.module || topUi.module
    const declaredSlots = hostingUi.slots ?? topUi.slots ?? hostingUi.interfaces ?? topUi.interfaces
    const slots = Array.isArray(declaredSlots) ? declaredSlots : declaredSlots && typeof declaredSlots === 'object' ? Object.entries(declaredSlots).map(([slot, value]) => typeof value === 'string' ? { slot, export: value } : { slot, ...(value as object) }) : []
    const declared = slots.map((slot) => slotDeclaration(slot, parentModule)).find((slot) => slot?.overlay)
    const legacy = slotDeclaration(hostingUi.overlay || topUi.overlay, parentModule, hostingUi.overlay_purposes || topUi.overlay_purposes)
    const overlay = declared?.overlay || legacy?.overlay
    if (!overlay) continue
    const module = safeModulePath(declared?.module || legacy?.module || parentModule) || 'assets/index.js'
    rows.push({
      pluginType,
      overlay,
      module,
      purposes: declared?.overlay ? declared.purposes : legacy?.purposes || [],
      purposeDeclared: declared?.overlay ? declared.purposeDeclared : legacy?.purposeDeclared || false,
    })
  }
  return rows
}

export type OverlayRuntimeObservation = { status?: string; reason?: string | null }

/** Native observation is authoritative; only legacy omission falls back to identity. */
export function overlayRuntimeAvailability(state: string | undefined, observation?: OverlayRuntimeObservation): {available:boolean;reason:string;reasonKey?:string} {
  if (observation) {
    if (observation.reason === 'not_registered_in_cordis') return { available: false, reason: '尚未接入当前运行环境', reasonKey: 'availability.notRegistered' }
    if (state === 'ACTIVE' && observation.status === 'fresh') return { available: true, reason: '' }
    if (state === 'DISPOSED' || state === 'stopped' || state === 'disabled') return { available: false, reason: '插件已停用或尚未启动', reasonKey: 'availability.stopped' }
    if (state === 'FAILED') return { available: false, reason: '插件启动失败', reasonKey: 'availability.failed' }
    return { available: false, reason: '尚未取得插件当前可用状态', reasonKey: 'availability.unobserved' }
  }
  const available = state == null || state === '' || state === 'ready'
  return { available, reason: available ? '' : '插件未启用或未就绪', ...(available?{}:{reasonKey:'availability.notReady'}) }
}

export function filterAvailableOverlayPlugins<T extends { pluginType: string }>(
  candidates: T[], runtimeStates: ReadonlyMap<string, string | undefined>,
  observations: ReadonlyMap<string, OverlayRuntimeObservation> = new Map(),
): T[] {
  return candidates.filter((candidate) => overlayRuntimeAvailability(
    runtimeStates.get(candidate.pluginType), observations.get(candidate.pluginType),
  ).available)
}

export type OverlayPurposeResolution<T extends { purposes?: string[]; purposeDeclared?: boolean }> = {
  status: 'matched' | 'legacy' | 'missing' | 'ambiguous'
  candidates: T[]
}

/** Resolve a declared generic purpose without guessing among unrelated overlays. */
export function resolveOverlayPurpose<T extends { purposes?: string[]; purposeDeclared?: boolean }>(
  candidates: T[], purpose: string,
): OverlayPurposeResolution<T> {
  const matches = candidates.filter((candidate) => candidate.purposes?.includes(purpose))
  if (matches.length === 1) return { status: 'matched', candidates: matches }
  if (matches.length > 1) return { status: 'ambiguous', candidates: matches }
  const hasDeclarations = candidates.some((candidate) => candidate.purposeDeclared)
  const legacy = hasDeclarations ? [] : candidates.filter((candidate) => !candidate.purposeDeclared)
  if (legacy.length === 1) return { status: 'legacy', candidates: legacy }
  return { status: 'missing', candidates: [] }
}

export { OVERLAY_ROOT }
