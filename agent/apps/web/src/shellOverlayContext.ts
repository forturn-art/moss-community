export type ShellOverlaySource = {
  conversation_id?: string
  message_id?: string
  run_id?: string
}

export type ShellOverlayLocation = {
  route?: string
  title?: string
}

export type ShellOverlaySelection = {
  comment?: string
  expected?: string
  region?: ShellOverlayRegion
  text?: string
  label?: string
  selector?: string
  tag_name?: string
  selection_mode?: string
  start?: number
  end?: number
  row?: number
  column?: number
  truncated?: boolean
  position_limited?: boolean
}

export type ShellOverlayRegion = {
  x: number; y: number; width: number; height: number
  viewport_width: number; viewport_height: number; scroll_x: number; scroll_y: number
}

export function normalizeShellOverlayRegion(value: unknown): ShellOverlayRegion | undefined {
  if (!value || typeof value !== 'object') return undefined
  const row = value as Record<string, unknown>
  const keys = ['x', 'y', 'width', 'height', 'viewport_width', 'viewport_height', 'scroll_x', 'scroll_y'] as const
  if (keys.some((key) => typeof row[key] !== 'number' || !Number.isFinite(row[key]) || Number(row[key]) < 0 || Number(row[key]) > 1000000)) return undefined
  const region = Object.fromEntries(keys.map((key) => [key, Math.round(Number(row[key]))])) as ShellOverlayRegion
  if (region.width < 1 || region.height < 1 || region.viewport_width < 1 || region.viewport_height < 1
      || region.viewport_width > 16384 || region.viewport_height > 16384
      || region.x + region.width > region.viewport_width || region.y + region.height > region.viewport_height) return undefined
  return region
}

export type ShellOverlayDraft = {
  description: string
  expected?: string
  intent: 'submit'
  request_id: string
}

export type ShellOverlayContextValue = {
  mark_revision?: number
  view?: string
  route?: string
  location?: ShellOverlayLocation
  source?: ShellOverlaySource
  anchor?: Record<string, unknown> | null
  selection?: ShellOverlaySelection
  draft?: ShellOverlayDraft
}

export type ShellOverlayEventDetail = {
  purpose?: string
  source?: ShellOverlaySource
  location?: ShellOverlayLocation
  anchor?: Record<string, unknown> | null
  draft?: ShellOverlayDraft
}

export const SHELL_OVERLAY_OPEN_EVENT = 'dsh:shell-overlay:open'
export const SHELL_OVERLAY_CONTEXT_EVENT = 'dsh:shell-overlay:context-change'

const SOURCE_ATTRIBUTES: Array<[string, keyof ShellOverlaySource]> = [
  ['data-shell-overlay-conversation-id', 'conversation_id'],
  ['data-shell-overlay-message-id', 'message_id'],
  ['data-shell-overlay-run-id', 'run_id'],
]

const MAX_SOURCE_VALUE = 256
const MAX_SELECTION_TEXT = 1000
const MAX_SELECTION_OFFSET = 100000
const MAX_DRAFT_DESCRIPTION = 4000
const MAX_DRAFT_EXPECTED = 2000
const MAX_DRAFT_REQUEST_ID = 128

function boundedString(value: unknown, max = MAX_SOURCE_VALUE): string | undefined {
  if (typeof value !== 'string') return undefined
  const normalized = value.trim()
  return normalized ? normalized.slice(0, max) : undefined
}

export function normalizeShellOverlaySource(value: unknown): ShellOverlaySource | undefined {
  if (!value || typeof value !== 'object') return undefined
  const row = value as Record<string, unknown>
  const source: ShellOverlaySource = {}
  for (const key of ['conversation_id', 'message_id', 'run_id'] as const) {
    const normalized = boundedString(row[key])
    if (normalized) source[key] = normalized
  }
  return Object.values(source).some(Boolean) ? source : undefined
}

export function normalizeShellOverlayLocation(value: unknown): ShellOverlayLocation | undefined {
  if (!value || typeof value !== 'object') return undefined
  const row = value as Record<string, unknown>
  const location: ShellOverlayLocation = {
    route: boundedString(row.route, 512),
    title: boundedString(row.title, 256),
  }
  return Object.values(location).some(Boolean) ? location : undefined
}

export function normalizeShellOverlayDraft(value: unknown): ShellOverlayDraft | undefined {
  if (!value || typeof value !== 'object') return undefined
  const row = value as Record<string, unknown>
  const description = boundedString(row.description, MAX_DRAFT_DESCRIPTION)
  const requestId = boundedString(row.request_id, MAX_DRAFT_REQUEST_ID)
  if (!description || row.intent !== 'submit' || !requestId || !/^[A-Za-z0-9._:-]{1,128}$/.test(requestId)) return undefined
  const expected = boundedString(row.expected, MAX_DRAFT_EXPECTED)
  return {
    description,
    ...(expected ? { expected } : {}),
    intent: 'submit',
    request_id: requestId,
  }
}

export function shellOverlaySourceFromElement(target: EventTarget | null): ShellOverlaySource | undefined {
  let node: any = target
  if (node && node.nodeType === 3) node = node.parentElement
  const source: ShellOverlaySource = {}
  while (node && typeof node.getAttribute === 'function') {
    for (const [attribute, key] of SOURCE_ATTRIBUTES) {
      if (source[key]) continue
      source[key] = boundedString(node.getAttribute(attribute))
    }
    node = node.parentElement
  }
  return Object.values(source).some(Boolean) ? source : undefined
}

export function shellOverlayElementIsVisible(target: unknown): boolean {
  let node: any = target
  if (node && node.nodeType === 3) node = node.parentElement
  if (!node || typeof node.getClientRects !== 'function') return false
  let current = node
  while (current && typeof current.getAttribute === 'function') {
    if (current.hasAttribute?.('hidden') || current.getAttribute('aria-hidden') === 'true') return false
    if (current.tagName === 'DETAILS' && !current.hasAttribute('open') && (current !== node || (target as any)?.nodeType === 3)) {
      const summary = Array.from(current.children as HTMLCollectionOf<Element>).find(child => child.tagName === 'SUMMARY')
      if (!summary?.contains(node)) return false
    }
    try {
      const style = window.getComputedStyle(current)
      if (style.display === 'none' || style.contentVisibility === 'hidden' || Number(style.opacity || 1) === 0) return false
    } catch { /* rect checks below remain the fallback */ }
    current = current.parentElement
  }
  try {
    const style = window.getComputedStyle(node)
    return style.display !== 'none' && style.visibility !== 'hidden' && style.visibility !== 'collapse'
      && Number(style.opacity || 1) !== 0 && node.getClientRects().length > 0
  } catch {
    return node.getClientRects().length > 0
  }
}

export function isShellOverlayPickBlocked(target: EventTarget | null): boolean {
  let node: any = target
  if (node && node.nodeType === 3) node = node.parentElement
  if (!node || typeof node.closest !== 'function') return true
  const editableBoundary = node.closest('[contenteditable]')
  const editableValue = editableBoundary?.getAttribute('contenteditable')?.trim().toLowerCase()
  const editable = editableBoundary ? editableValue !== 'false' : Boolean(node.isContentEditable)
  return !shellOverlayElementIsVisible(node) || editable || Boolean(node.closest(
    '[data-shell-overlay="1"], .shell-overlay-root, button, a, input, textarea, select, option, [role="button"], [role="link"], [data-shell-overlay-ignore-pick], [hidden], [aria-hidden="true"]',
  ))
}

export function normalizeShellOverlaySelection(input: {
  comment?: string
  expected?: string
  region?: unknown
  text: string
  label?: string
  selector?: string
  tag_name?: string
  selection_mode: string
  start?: number
  end?: number
  same_visible_block: boolean
  visible: boolean
  editable: boolean
}): ShellOverlaySelection | null {
  const raw = String(input.text || '')
  const label = boundedString(input.label, 120) || raw.trim().replace(/\s+/g, ' ').slice(0, 120)
  if (!input.same_visible_block || !input.visible || input.editable || (!raw.trim() && !label)) return null
  const validOffsets = Number.isInteger(input.start) && Number.isInteger(input.end)
    && Number(input.start) >= 0 && Number(input.end) >= Number(input.start)
  const positionLimited = validOffsets && Number(input.end) > MAX_SELECTION_OFFSET
  const output: ShellOverlaySelection = {
    ...(input.comment ? { comment: input.comment.slice(0, 2000) } : {}),
    ...(input.expected ? { expected: input.expected.slice(0, 2000) } : {}),
    ...(normalizeShellOverlayRegion(input.region) ? { region: normalizeShellOverlayRegion(input.region) } : {}),
    text: raw.slice(0, MAX_SELECTION_TEXT),
    label,
    selector: boundedString(input.selector, 512),
    tag_name: boundedString(input.tag_name, 32),
    selection_mode: boundedString(input.selection_mode, 32),
    truncated: raw.length > MAX_SELECTION_TEXT,
    position_limited: Boolean(positionLimited),
  }
  if (validOffsets && !positionLimited) {
    output.start = Number(input.start)
    output.end = Number(input.end)
  }
  return output
}

function dispatchOverlayEvent(type: string, detail: ShellOverlayEventDetail): void {
  if (typeof window === 'undefined' || typeof window.dispatchEvent !== 'function') return
  window.dispatchEvent(new CustomEvent(type, { detail }))
}

export function openShellOverlay(detail: ShellOverlayEventDetail): void {
  dispatchOverlayEvent(SHELL_OVERLAY_OPEN_EVENT, {
    purpose: boundedString(detail.purpose, 64),
    source: normalizeShellOverlaySource(detail.source),
    location: normalizeShellOverlayLocation(detail.location),
    draft: normalizeShellOverlayDraft(detail.draft),
  })
}

export function updateShellOverlayContext(detail: ShellOverlayEventDetail): void {
  dispatchOverlayEvent(SHELL_OVERLAY_CONTEXT_EVENT, {
    source: normalizeShellOverlaySource(detail.source),
    location: normalizeShellOverlayLocation(detail.location),
    draft: undefined,
  })
}
