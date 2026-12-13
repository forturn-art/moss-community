/**
 * Generic shell.overlay host: discover + mount + pick anchors.
 * No plugin-id special cases.
 */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { getAccount, getToken } from './auth'
import { hostedPluginModuleUrl } from './hosted-plugin-module-url'
import {localizationHost} from './localization/browser'
import {useOverlayMessages} from './localization/useOverlayMessages'
import {OVERLAY_BASE,overlayText,overlayConcat,overlayError,overlayFailure,overlayDescriptor,type OverlayText,type OverlayMessageDescriptor} from './localization/overlay.mjs'
import {
  OVERLAY_ROOT,
  cssPathFor,
  filterAvailableOverlayPlugins,
  overlayRuntimeAvailability,
  type OverlayRuntimeObservation,
  isOverlayChrome,
  makeAnchor,
  resolveOverlayPurpose,
  selectOverlayPlugins,
  type ShellAnchor,
} from './shellOverlayPick'
import {
  isShellOverlayPickBlocked,
  normalizeShellOverlayDraft,
  normalizeShellOverlaySelection,
  normalizeShellOverlayRegion,
  normalizeShellOverlaySource,
  SHELL_OVERLAY_CONTEXT_EVENT,
  SHELL_OVERLAY_OPEN_EVENT,
  shellOverlayElementIsVisible,
  shellOverlaySourceFromElement,
  type ShellOverlayContextValue,
  type ShellOverlaySelection,
} from './shellOverlayContext'

const API = '/api/v1'
const FAB_POS_KEY = 'dsh_overlay_fab_pos'
const noticeDescriptors=new WeakMap<Event,OverlayMessageDescriptor>()

type OverlayCandidate = {
  pluginType: string
  overlay: string
  module: string
  purposes: string[]
  purposeDeclared: boolean
  identity: any
  owner: string
  ui: {module: string; asset_revision?: unknown; [key: string]: unknown}
}

type Props = {
  view: string
  mobile?: boolean
  discoverUrl?: string
  mockDiscovered?: any[]
}

async function loadModule(pluginType: string, ui: {module: string; asset_revision?: unknown}) {
  const url = hostedPluginModuleUrl(pluginType, ui)
  return import(/* @vite-ignore */ url)
}

function readToken(): string {
  try {
    return getToken() || localStorage.getItem('dsh_token') || ''
  } catch {
    return ''
  }
}

const TEXT_BLOCK_SELECTOR = 'p,li,td,th,pre,blockquote,h1,h2,h3,h4,h5,h6,[data-shell-overlay-block]'

function isWithinEditable(element: Element): boolean {
  const boundary = element.closest('[contenteditable]')
  if (boundary) return boundary.getAttribute('contenteditable')?.trim().toLowerCase() !== 'false'
  return Boolean((element as HTMLElement).isContentEditable)
}

function elementForNode(node: Node | null): Element | null {
  if (!node) return null
  return node.nodeType === Node.ELEMENT_NODE ? node as Element : node.parentElement
}

function isRenderedTextNode(node: Text): boolean {
  const parent = node.parentElement
  if (!parent || isWithinEditable(parent) || parent.closest(
    '[data-shell-overlay="1"], .shell-overlay-root, button, a, input, textarea, select, option, [role="button"], [role="link"], [data-shell-overlay-ignore-pick]',
  )) return false
  if (!shellOverlayElementIsVisible(node)) return false
  try {
    const textRange = document.createRange()
    textRange.selectNodeContents(node)
    return textRange.getClientRects().length > 0
  } catch { return false }
}

function renderedSelection(range: Range, block: Element): { text: string; start: number; end: number } | null {
  if (range.startContainer.nodeType !== Node.TEXT_NODE || range.endContainer.nodeType !== Node.TEXT_NODE) return null
  let text = ''
  let offset = 0
  let start: number | undefined
  let end: number | undefined
  const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT)
  let current = walker.nextNode()
  while (current) {
    const node = current as Text
    const content = node.nodeValue || ''
    if (isRenderedTextNode(node)) {
      const from = node === range.startContainer ? Math.max(0, Math.min(content.length, range.startOffset)) : 0
      const to = node === range.endContainer ? Math.max(0, Math.min(content.length, range.endOffset)) : content.length
      if (node === range.startContainer) start = offset + from
      if (node === range.endContainer) end = offset + to
      let intersects = false
      try { intersects = range.intersectsNode(node) } catch { /* retain a safe empty result */ }
      if (intersects && to > from) text += content.slice(from, to)
      offset += content.length
    }
    current = walker.nextNode()
  }
  return start === undefined || end === undefined ? null : { text, start, end }
}

function visibleTextForElement(element: Element): string {
  let text = ''
  const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT)
  let current = walker.nextNode()
  while (current && text.length <= 1000) {
    const node = current as Text
    if (isRenderedTextNode(node)) {
      const content = node.nodeValue || ''
      text += content.slice(0, 1001 - text.length)
    }
    current = walker.nextNode()
  }
  return text
}

function selectionLabel(element: Element, text: string): string {
  return text.trim().replace(/\s+/g, ' ').slice(0, 120) || element.tagName.toLowerCase()
}

function captureTextSelection(target: EventTarget | null): { element: Element; selection: ShellOverlaySelection } | null {
  const selected = window.getSelection()
  if (!selected || selected.rangeCount !== 1 || selected.isCollapsed) return null
  const range = selected.getRangeAt(0)
  const start = elementForNode(range.startContainer)
  const end = elementForNode(range.endContainer)
  const hit = elementForNode(target as Node | null)
  if (!start || !end || !hit) return null
  const startBlock = start.closest(TEXT_BLOCK_SELECTOR)
  const endBlock = end.closest(TEXT_BLOCK_SELECTOR)
  if (!startBlock || startBlock !== endBlock || hit.closest(TEXT_BLOCK_SELECTOR) !== startBlock || !shellOverlayElementIsVisible(startBlock)
      || isShellOverlayPickBlocked(start) || isShellOverlayPickBlocked(end)) return null
  const visibleSelection = renderedSelection(range, startBlock)
  if (!visibleSelection?.text.trim()) return null
  const bounds=range.getBoundingClientRect()
  const region=normalizeShellOverlayRegion({x:Math.max(0,bounds.left),y:Math.max(0,bounds.top),
    width:Math.max(0,Math.min(window.innerWidth,bounds.right)-Math.max(0,bounds.left)),
    height:Math.max(0,Math.min(window.innerHeight,bounds.bottom)-Math.max(0,bounds.top)),
    viewport_width:window.innerWidth,viewport_height:window.innerHeight,scroll_x:window.scrollX,scroll_y:window.scrollY})
  const selection = normalizeShellOverlaySelection({
    region,
    text: visibleSelection.text, label: selectionLabel(startBlock, visibleSelection.text), selector: cssPathFor(startBlock, 6, false),
    tag_name: startBlock.tagName.toLowerCase(), selection_mode: 'text',
    start: visibleSelection.start, end: visibleSelection.end, same_visible_block: true,
    visible: true, editable: false,
  })
  return selection ? { element: startBlock, selection } : null
}

export default function ShellOverlayHost({ view, mobile = false, discoverUrl, mockDiscovered }: Props) {
  const {t,text}=useOverlayMessages()
  const account = getAccount()
  const scopeKey = JSON.stringify([readToken(),account?.id,account?.tenant_id])
  const [identityRevision,identityTick]=useState(0)
  useEffect(()=>{const change=(event:StorageEvent)=>{if(!event.key||['dsh_token','dsh_account'].includes(event.key))identityTick(value=>value+1)};window.addEventListener('storage',change);return()=>window.removeEventListener('storage',change)},[])
  const [open, setOpen] = useState(false)
  const [picking, setPicking] = useState(false)
  const [pickMode, setPickMode] = useState<'element' | 'text' | 'region' | 'message'>('region')
  const [marksVisible, setMarksVisible] = useState(true)
  const visibleRegions = useRef(new WeakSet<object>())
  const [dragBox, setDragBox] = useState<{x:number;y:number;width:number;height:number} | null>(null)
  const [pickHint, setPickHint] = useState<OverlayText>('')
  const [anchors, setAnchors] = useState<ShellAnchor[]>([])
  const [candidates, setCandidates] = useState<OverlayCandidate[]>([])
  const [activePid, setActivePid] = useState<string | null>(null)
  const [requestedPurpose, setRequestedPurpose] = useState<string | null>('feedback')
  const [error, setError] = useState<OverlayText>('')
  const [reason, setReason] = useState<OverlayText>('')
  const [pos, setPos] = useState(() => {
    try {
      const raw = localStorage.getItem(FAB_POS_KEY)
      if (raw) {
        const p = JSON.parse(raw)
        if (typeof p?.right === 'number' && typeof p?.bottom === 'number') return p as { right: number; bottom: number }
      }
    } catch { /* ignore */ }
    return { right: 20, bottom: 20 }
  })

  // Keep the draggable overlay clear of the composer without overwriting its saved position.
  const [composerBounds, setComposerBounds] = useState<{ top: number; left: number; right: number } | null>(null)
  useEffect(() => {
    let composer: Element | null = null
    let frame = 0
    const resize = new ResizeObserver(() => schedule())
    const measure = () => {
      frame = 0
      const current = document.querySelector('.mobile-composer') || document.querySelector('.chat-compose-area')
      if (current !== composer) {
        resize.disconnect()
        composer = current
        if (composer) resize.observe(composer)
      }
      const rect = composer?.getBoundingClientRect()
      setComposerBounds(previous => {
        if (!rect) return previous === null ? previous : null
        if (previous?.top === rect.top && previous.left === rect.left && previous.right === rect.right) return previous
        return {top:rect.top,left:rect.left,right:rect.right}
      })
    }
    const schedule = () => { if (!frame) frame = requestAnimationFrame(measure) }
    // Navigation can replace the composer while the shell view remains "chat".
    const mutations = new MutationObserver(schedule)
    mutations.observe(document.body, {childList:true,subtree:true})
    schedule()
    window.addEventListener('resize', schedule)
    return () => { cancelAnimationFrame(frame); resize.disconnect(); mutations.disconnect(); window.removeEventListener('resize', schedule) }
  }, [view])
  const overlapsComposer = composerBounds && window.innerWidth - pos.right > composerBounds.left && window.innerWidth - pos.right - 25 < composerBounds.right
  // The default mobile settings position uses the bottom gap; custom drag positions stay intact.
  const preferredBottom = mobile && view === 'set' && pos.bottom === 20 ? 8 : pos.bottom
  const displayBottom = overlapsComposer ? Math.max(preferredBottom, window.innerHeight - composerBounds.top + 12) : preferredBottom
  const panelMaxHeight = `min(78vh,720px,calc(100vh - ${displayBottom + 76}px))`

  const dragRef = useRef<{ ox: number; oy: number; or: number; ob: number; moved: boolean } | null>(null)
  const posRef = useRef(pos)
  const openRef = useRef(open)
  openRef.current = open
  const mountRef = useRef<HTMLDivElement>(null)
  const anchorsRef = useRef<ShellAnchor[]>([])
  const listenersRef = useRef<Array<(a: ShellAnchor[]) => void>>([])
  const selectionRef = useRef<ShellOverlaySelection | undefined>(undefined)
  const selectionListenersRef = useRef<Array<(s: ShellOverlaySelection | undefined) => void>>([])
  const contextRef = useRef<ShellOverlayContextValue>({ view, route: view, location: { route: view, title: view } })
  const contextListenersRef = useRef<Array<(context: ShellOverlayContextValue) => void>>([])
  const pickingRef = useRef(false)
  const scopeKeyRef = useRef(scopeKey)
  const candidateGenerationRef = useRef(0)
  scopeKeyRef.current = scopeKey

  const purposeResolution = requestedPurpose
    ? resolveOverlayPurpose(candidates, requestedPurpose)
    : { status: candidates.length ? 'matched' as const : 'missing' as const, candidates }
  const purposeCandidates = requestedPurpose ? purposeResolution.candidates : candidates
  const effectiveActivePid = activePid && purposeCandidates.some((candidate) => candidate.pluginType === activePid)
    ? activePid
    : purposeCandidates.length === 1 ? purposeCandidates[0].pluginType : null
  const empty = !candidates.length || (!!requestedPurpose && purposeCandidates.length === 0)
  const choiceHint = purposeResolution.status === 'ambiguous'
    ? t('purposeAmbiguous',{purpose:requestedPurpose||''})
    : purposeResolution.status === 'missing' && requestedPurpose
      ? t('purposeMissing',{purpose:requestedPurpose||''})
      : ''

  useEffect(() => { anchorsRef.current = anchors }, [anchors])
  useEffect(() => { posRef.current = pos }, [pos])
  useEffect(() => { pickingRef.current = picking }, [picking])

  const publishContext = useCallback((next: ShellOverlayContextValue) => {
    contextRef.current = {
      ...next,
      source: normalizeShellOverlaySource(next.source),
      draft: normalizeShellOverlayDraft(next.draft),
    }
    contextListenersRef.current.forEach((cb) => cb(contextRef.current))
  }, [])

  const changeMarks = useCallback((next: ShellAnchor[], notify = true, source = contextRef.current.source) => {
    anchorsRef.current = next
    setAnchors(next)
    const last = next[next.length-1]
    selectionRef.current = last?.selection
    contextRef.current={...contextRef.current,source,anchor:last || null,selection:last?.selection,
      mark_revision:(contextRef.current.mark_revision || 0)+1}
    if (notify) {
      listenersRef.current.forEach(cb => cb(next))
      selectionListenersRef.current.forEach(cb => cb(last?.selection))
      publishContext(contextRef.current)
    }
  }, [publishContext])

  const continuousPickRef = useRef(false)

  const pickApi = useMemo(() => ({
    start(mode: 'element' | 'text' | 'region' | 'message' = 'region', continuous = false) { continuousPickRef.current=continuous; setDragBox(null); setPickMode(mode); setPickHint(''); setPicking(true) },
    update(index: number, comment: string, notify = true, expected?: string) {
      if (!Number.isInteger(index) || !anchorsRef.current[index]) return
      const next=anchorsRef.current.map((mark,i) => i === index ? {...mark,selection:{...mark.selection,comment:String(comment).slice(0,2000),...(expected === undefined ? {} : {expected:String(expected).slice(0,2000)})}} : mark)
      changeMarks(next,notify)
    },
    remove(index: number, notify = true) {
      if (!Number.isInteger(index) || !anchorsRef.current[index]) return
      const next=anchorsRef.current.filter((_,i) => i !== index)
      changeMarks(next,notify)
    },
    stop() { setPicking(false); setOpen(true) },
    clear() { setDragBox(null); changeMarks([]) },
    restore(rows: ShellAnchor[], notify = true) {
      if (!Array.isArray(rows)) return
      const next:ShellAnchor[]=[]
      for (const row of rows.slice(0,20)) {
        const raw=row?.selection
        if (!raw) continue
        const selection=normalizeShellOverlaySelection({...raw,text:raw.text || '',selection_mode:raw.selection_mode || 'element',same_visible_block:true,visible:true,editable:false})
        if (!selection) continue
        next.push({anchorType:'element',label:selection.label || '页面位置',selection,source:normalizeShellOverlaySource(row.source),view:typeof row.view==='string'?row.view.slice(0,512):undefined})
      }
      setMarksVisible(false)
      changeMarks(next,notify)
    },
    getAnchors() { return [...anchorsRef.current] },
    getSelection() { return selectionRef.current },
    getContext() { return { ...contextRef.current } },
    onChange(cb: (a: ShellAnchor[]) => void) {
      listenersRef.current.push(cb)
      return () => { listenersRef.current = listenersRef.current.filter((x) => x !== cb) }
    },
    onSelection(cb: (selection: ShellOverlaySelection | undefined) => void) {
      selectionListenersRef.current.push(cb)
      return () => { selectionListenersRef.current = selectionListenersRef.current.filter((x) => x !== cb) }
    },
    onNotice(cb: (notice: string, presentation?:OverlayMessageDescriptor) => void) {
      const wrapped = (event: Event) => cb((event as CustomEvent<string>).detail || '',noticeDescriptors.get(event))
      window.addEventListener('dsh:shell-overlay:pick-notice', wrapped)
      return () => window.removeEventListener('dsh:shell-overlay:pick-notice', wrapped)
    },
  }), [publishContext, changeMarks])

  const refreshCandidates = useCallback(async () => {
    const generation = ++candidateGenerationRef.current
    const owner = scopeKey
    const token = readToken()
    if (!token) {
      if (owner !== scopeKeyRef.current || generation !== candidateGenerationRef.current) return
      setCandidates([])
      setActivePid(null)
      setReason(overlayText('tokenMissing'))
      return
    }
    try {
      setError('')
      let discovered = mockDiscovered
      if (!discovered) {
        const res = await fetch(discoverUrl || `${API}/plugins/discover`, {
          headers: { Authorization: 'Bearer ' + token },
        })
        if (!res.ok) throw overlayError('discoverHttp',{status:res.status})
        discovered = await res.json()
      }
      const discoveredRows = Array.isArray(discovered) ? discovered : []
      const declared = selectOverlayPlugins(discoveredRows)
      if (owner !== scopeKeyRef.current || generation !== candidateGenerationRef.current) return
      if (!declared.length) {
        setCandidates([])
        setActivePid(null)
        setReason(overlayText('noOverlay'))
        return
      }

      const runtimeStates = new Map<string, string | undefined>(discoveredRows.map((meta: any) => [
        String(meta.plugin_type || meta.id || ''),
        typeof meta.state === 'string' ? meta.state : undefined,
      ]))
      const observations = new Map<string, OverlayRuntimeObservation>(discoveredRows
        .filter((meta: any) => meta.observation && typeof meta.observation === 'object')
        .map((meta: any) => [String(meta.plugin_type || meta.id || ''), meta.observation]))
      const labels = new Map<string, string>(discoveredRows.map((meta: any) => [
        String(meta.plugin_type || meta.id || ''), String(meta.label || meta.name || meta.plugin_type || meta.id || ''),
      ]))
      const activeDeclarations = filterAvailableOverlayPlugins(declared, runtimeStates, observations)
      const next: OverlayCandidate[] = []
      const rejects: OverlayText[] = declared
        .filter((row) => !overlayRuntimeAvailability(runtimeStates.get(row.pluginType), observations.get(row.pluginType)).available)
        .map((row) => {const availability=overlayRuntimeAvailability(runtimeStates.get(row.pluginType),observations.get(row.pluginType));return overlayConcat([labels.get(row.pluginType)||row.pluginType,'：',availability.reasonKey?overlayText(availability.reasonKey):availability.reason])})
      for (const row of activeDeclarations) {
        try {
          const idRes = await fetch(`${API}/hosted-plugins/${row.pluginType}/identity`, {
            headers: { Authorization: 'Bearer ' + token },
          })
          if (!idRes.ok) {
            rejects.push(overlayConcat([row.pluginType,': ',overlayText('identityHttp',{status:idRes.status})]))
            continue
          }
          const body = await idRes.json()
          if (owner !== scopeKeyRef.current || generation !== candidateGenerationRef.current) return
          const identity = body.identity || body
          const declaredIdentityUi = selectOverlayPlugins([{
            plugin_type: row.pluginType,
            ui: body.ui || identity.ui,
            hosting: body.hosting,
          }])[0]
          const identityUi = body.ui || identity.ui
          // Current services project their complete declaration; explicit null cancels it.
          // Only services omitting all overlay declaration fields need legacy discovery.
          const hasIdentityDeclaration = [identityUi, body.hosting?.ui].some(ui => ui &&
            ['overlay', 'slots', 'interfaces'].some(key => Object.prototype.hasOwnProperty.call(ui, key)))
          const declaration = hasIdentityDeclaration ? declaredIdentityUi : row
          const overlay = declaration?.overlay
          const module = declaration?.module
          if (!overlay || !module) {
            rejects.push(overlayConcat([row.pluginType,': ',overlayText('noExport')]))
            continue
          }
          const ui = {...(body.ui || identity.ui || {}), module}
          hostedPluginModuleUrl(row.pluginType, ui) // reject malformed version metadata before offering the entry
          next.push({ ...row, ...declaration, pluginType: row.pluginType, overlay, module, identity, ui, owner })
        } catch (e: any) {
          rejects.push(overlayConcat([row.pluginType,': ',overlayFailure(e,'identityFailed')]))
        }
      }
      if (owner !== scopeKeyRef.current || generation !== candidateGenerationRef.current) return
      setCandidates(next)
      setActivePid((cur) => (cur && next.some((n) => n.pluginType === cur) ? cur : (next.length === 1 ? next[0].pluginType : null)))
      setReason(next.length?'':overlayConcat([overlayText('unavailable'),rejects.length?overlayConcat(rejects,'；'):overlayText('awaiting')]))
    } catch (e: any) {
      if (owner !== scopeKeyRef.current || generation !== candidateGenerationRef.current) return
      setCandidates([])
      setActivePid(null)
      setError(overlayFailure(e,'discoverFailed'))
      setReason(overlayFailure(e,'discoverFailed'))
    }
  }, [discoverUrl, mockDiscovered, scopeKey,identityRevision])

  useEffect(() => { void refreshCandidates() }, [refreshCandidates])
  useEffect(() => {
    if (open && !candidates.length) void refreshCandidates()
  }, [open, candidates.length, refreshCandidates])

  useLayoutEffect(() => {
    const resetSource = () => {
      selectionRef.current = undefined
      selectionListenersRef.current.forEach((cb) => cb(undefined))
      anchorsRef.current = []
      setAnchors([])
      listenersRef.current.forEach((cb) => cb([]))
      setPicking(false)
      setDragBox(null)
      publishContext({ view, route: view, location: { route: view, title: view }, anchor: null, draft: undefined })
    }
    resetSource()
    setDragBox(null)
    setRequestedPurpose('feedback')
    setActivePid(null)
    setOpen(false)
  }, [scopeKey, view, publishContext,identityRevision])

  useLayoutEffect(() => {
    const onContext = (event: Event) => {
      const detail = (event as CustomEvent<any>).detail || {}
      selectionRef.current = undefined
      selectionListenersRef.current.forEach((cb) => cb(undefined))
      anchorsRef.current = []
      setAnchors([])
      listenersRef.current.forEach((cb) => cb([]))
      setPicking(false)
      setDragBox(null)
      publishContext({
        ...contextRef.current,
        source: normalizeShellOverlaySource(detail.source),
        location: detail.location || contextRef.current.location,
        anchor: null,
        selection: undefined,
        draft: undefined,
      })
    }
    const onOpen = (event: Event) => {
      const detail = (event as CustomEvent<any>).detail || {}
      selectionRef.current = undefined
      selectionListenersRef.current.forEach((cb) => cb(undefined))
      anchorsRef.current = []
      setAnchors([])
      listenersRef.current.forEach((cb) => cb([]))
      publishContext({
        view, route: view,
        source: normalizeShellOverlaySource(detail.source),
        location: detail.location || { route: view, title: view },
        anchor: detail.anchor || null,
        selection: undefined,
        draft: normalizeShellOverlayDraft(detail.draft),
      })
      setPicking(false)
      setActivePid(null)
      setRequestedPurpose(typeof detail.purpose === 'string' && detail.purpose ? detail.purpose : 'feedback')
      setOpen(true)
    }
    window.addEventListener(SHELL_OVERLAY_CONTEXT_EVENT, onContext)
    window.addEventListener(SHELL_OVERLAY_OPEN_EVENT, onOpen)
    return () => {
      window.removeEventListener(SHELL_OVERLAY_CONTEXT_EVENT, onContext)
      window.removeEventListener(SHELL_OVERLAY_OPEN_EVENT, onOpen)
    }
  }, [publishContext, view])

  useEffect(() => {
    if (!picking) return
    const finish = (element: Element, selection?: ShellOverlaySelection) => {
      if (anchorsRef.current.length >= 20) { setPickHint(overlayText('maxMarks')); setPicking(false); setOpen(true); return }
      const source = shellOverlaySourceFromElement(element)
      const anchor = makeAnchor(element, view, source, { safeSelection: true })
      if (selection) {
        anchor.selection = selection
        anchor.label = selection.label || element.tagName.toLowerCase()
        anchor.textSnippet = (selection.text || '').slice(0, 160) || undefined
      } else {
        const visibleText = visibleTextForElement(element)
        const elementSelection = normalizeShellOverlaySelection({
          text: visibleText, label: selectionLabel(element, visibleText), selector: anchor.cssPath,
          tag_name: element.tagName.toLowerCase(), selection_mode: pickMode==='message' ? 'message' : 'element', same_visible_block: true,
          visible: shellOverlayElementIsVisible(element), editable: false,
        }) || { label: element.tagName.toLowerCase(), selection_mode: 'element', selector: anchor.cssPath, tag_name: element.tagName.toLowerCase(), truncated: false, position_limited: false }
        anchor.selection = elementSelection
        anchor.label = elementSelection.label || element.tagName.toLowerCase()
        anchor.textSnippet = (elementSelection.text || '').slice(0, 160) || undefined
      }
      const next = [...anchorsRef.current, anchor]
      changeMarks(next,true,source)
      if (selection?.region) visibleRegions.current.add(selection.region)
      setMarksVisible(true)
      setDragBox(null)
      if (!continuousPickRef.current) setPicking(false)
      setOpen(true)
      setPickHint(selection?.truncated?overlayText('truncated'):selection?.position_limited?overlayText('positionLimited'):'')
    }
    const notify=(key:string)=>{setPickHint(overlayText(key));const event=new CustomEvent('dsh:shell-overlay:pick-notice',{detail:OVERLAY_BASE[key]});noticeDescriptors.set(event,overlayDescriptor(key));window.dispatchEvent(event)}
    const onPick = (ev: MouseEvent) => {
      if (isOverlayChrome(ev.target)) return
      if (pickMode === 'region') { ev.preventDefault(); ev.stopImmediatePropagation(); return }
      if (pickMode === 'text') {
        ev.preventDefault()
        ev.stopImmediatePropagation()
        if (ev.type !== 'mouseup') return
        const picked = captureTextSelection(ev.target)
        if (!picked) {
          notify('textOnly')
          return
        }
        finish(picked.element, picked.selection)
        return
      }
      ev.preventDefault()
      ev.stopImmediatePropagation()
      const el = ev.target instanceof Element ? ev.target : null
      if (!el || isShellOverlayPickBlocked(el)) {
        notify('visibleOnly')
        return
      }
      if (pickMode==='message') {
        const reply=el.closest('[data-shell-overlay-message-id]')
        const source=reply && shellOverlaySourceFromElement(reply)
        if (!reply || !source?.conversation_id || !source.message_id) { notify('replyOnly'); return }
        finish(reply)
      } else finish(el)
    }
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') { ev.preventDefault(); setDragBox(null); setPicking(false); setOpen(true); setPickHint(overlayText('cancelled')) }
    }
    const point=(ev:PointerEvent)=>({x:Math.max(0,Math.min(ev.clientX,window.innerWidth)),y:Math.max(0,Math.min(ev.clientY,window.innerHeight))})
    const box=(a:{x:number;y:number},b:{x:number;y:number})=>({x:Math.min(a.x,b.x),y:Math.min(a.y,b.y),width:Math.abs(a.x-b.x),height:Math.abs(a.y-b.y)})
    let drag: {x:number;y:number;target:Element} | null = null
    const onDown = (ev: PointerEvent) => {
      if (pickMode !== 'region' || ev.button !== 0) return
      const surface=ev.target instanceof Element && ev.target.hasAttribute('data-shell-region-surface')
      if (isOverlayChrome(ev.target) && !surface) return
      ev.preventDefault(); ev.stopImmediatePropagation()
      const target = surface ? document.elementsFromPoint(ev.clientX,ev.clientY).find(el=>!isOverlayChrome(el)) : ev.target instanceof Element ? ev.target : null
      if (!target || !shellOverlayElementIsVisible(target)) return
      drag = {...point(ev),target}
      setDragBox({x:drag.x,y:drag.y,width:0,height:0})
    }
    const onMove = (ev: PointerEvent) => {
      if (!drag) return
      ev.preventDefault(); ev.stopImmediatePropagation()
      setDragBox(box(drag,point(ev)))
    }
    const onUp = (ev: PointerEvent) => {
      if (!drag) return
      ev.preventDefault(); ev.stopImmediatePropagation()
      const from=drag; drag=null
      const region=normalizeShellOverlayRegion({...box(from,point(ev)),viewport_width:window.innerWidth,viewport_height:window.innerHeight,scroll_x:window.scrollX,scroll_y:window.scrollY})
      if (!region || region.width<4 || region.height<4) { setDragBox(null); notify('dragHint'); return }
      finish(from.target,{label:'框选区域',selection_mode:'region',region})
    }
    const onCancel=()=>{drag=null;setDragBox(null);setPicking(false);setOpen(true)}
    document.addEventListener('pointercancel',onCancel,true)
    document.addEventListener('pointerdown',onDown,true)
    document.addEventListener('pointermove',onMove,true)
    document.addEventListener('pointerup',onUp,true)
    document.addEventListener('click', onPick, true)
    if (pickMode === 'text') document.addEventListener('mouseup', onPick, true)
    window.addEventListener('keydown', onKey, true)
    document.body.classList.add('shell-overlay-picking')
    return () => {
      document.removeEventListener('pointercancel',onCancel,true)
      document.removeEventListener('pointerdown',onDown,true)
      document.removeEventListener('pointermove',onMove,true)
      document.removeEventListener('pointerup',onUp,true)
      document.removeEventListener('click', onPick, true)
      document.removeEventListener('mouseup', onPick, true)
      window.removeEventListener('keydown', onKey, true)
      document.body.classList.remove('shell-overlay-picking')
    }
  }, [picking, pickMode, view, publishContext, changeMarks])

  useEffect(() => {
    if (!effectiveActivePid || !mountRef.current) return
    const cand = candidates.find((c) => c.pluginType === effectiveActivePid)
    if (!cand || cand.owner !== scopeKey) return
    const owner=scopeKey,token=readToken(),controller=new AbortController()
    let alive=true,invalidated=false,handle:any=null,mountElement:HTMLDivElement|null=null
    let resources:{destroy():void}|undefined
    const subscriptions:Array<()=>void>=[]
    const ownerNow=()=>JSON.stringify([readToken(),getAccount()?.id,getAccount()?.tenant_id])
    const current=()=>{
      if(alive&&!invalidated&&owner!==ownerNow()){invalidated=true;controller.abort();cleanup();identityTick(value=>value+1)}
      return alive&&!invalidated&&!controller.signal.aborted
    }
    const ensureCurrent=()=>{if(!current())throw new DOMException('Overlay identity changed','AbortError')}
    const cleanup=()=>{
      window.clearInterval(identityTimer);window.removeEventListener('storage',changed)
      const previous=handle;handle=null
      try{if(typeof previous==='function')previous();else previous?.destroy?.()}catch{/* plugin teardown */}
      for(const stop of subscriptions.splice(0))try{stop()}catch{/* listener teardown */}
      mountElement?.remove();mountElement=null
      resources?.destroy();resources=undefined
    }
    const changed=()=>{if(owner!==ownerNow()){invalidated=true;controller.abort();cleanup();if(alive)setError(overlayText('identityChanged'))}}
    window.addEventListener('storage',changed)
    const identityTimer=window.setInterval(changed,250)
    ;(async()=>{
      try{
        ensureCurrent()
        if(cand.ui.localization)resources=await localizationHost.acquireResources({pluginId:cand.pluginType,ui:cand.ui,signal:controller.signal,ensureCurrent,
          revalidate:async({signal})=>{ensureCurrent();const response=await fetch(`${API}/hosted-plugins/${cand.pluginType}/identity`,{headers:{Authorization:'Bearer '+token},signal,cache:'no-store',redirect:'error'});ensureCurrent();if(!response.ok)throw Error('locale_publication_unavailable');const body=await response.json();ensureCurrent();return body.ui||body.identity?.ui},
        }).catch(()=>undefined)
        ensureCurrent()
        const mod:any=await loadModule(cand.pluginType,cand.ui)
        ensureCurrent()
        const mountFn=mod[cand.overlay]
        if(typeof mountFn!=='function')throw overlayError('exportMissing',{name:cand.overlay,exports:Object.keys(mod).filter(key=>key.startsWith('mount')).join(', ')||overlayText('none')})
        const request=async(operation:string,p:any)=>{
          ensureCurrent()
          const response=await fetch(`${API}/hosted-plugins/${cand.pluginType}/${operation}`,{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+token},body:JSON.stringify(p),signal:controller.signal})
          ensureCurrent();const body=await response.json();ensureCurrent();return body
        }
        const ownedPick=Object.fromEntries(Object.entries(pickApi).map(([name,method])=>[name,(...args:any[])=>{
          ensureCurrent();if(name.startsWith('on')&&typeof args[0]==='function'){const callback=args[0];args[0]=(...values:any[])=>{if(current())callback(...values)}}
          const result=(method as (...args:any[])=>any)(...args);if(typeof result==='function')subscriptions.push(result);return result
        }]))
        mountElement=document.createElement('div');mountRef.current?.appendChild(mountElement)
        handle=await mountFn(mountElement,{
          client:{query:(p:any)=>request('query',p),invoke:(p:any)=>request('invoke',p)},identity:cand.identity,
          ui:{localization:localizationHost.capability(ensureCurrent,controller.signal)},signal:controller.signal,isCurrent:current,
          context:{...contextRef.current,getCurrent:()=>{ensureCurrent();return {...contextRef.current}},onChange:(cb:(context:ShellOverlayContextValue)=>void)=>{
            ensureCurrent();const listener=(context:ShellOverlayContextValue)=>{if(current())cb(context)};contextListenersRef.current.push(listener)
            const stop=()=>{contextListenersRef.current=contextListenersRef.current.filter(item=>item!==listener)};subscriptions.push(stop);return stop
          }},pick:ownedPick,
        })
        ensureCurrent();setError('')
      }catch(e:any){const wasCurrent=current();controller.abort();cleanup();if(wasCurrent)setError(overlayFailure(e,'mountFailed'))}
    })()
    return()=>{alive=false;controller.abort();window.clearInterval(identityTimer);window.removeEventListener('storage',changed);cleanup()}
  },[effectiveActivePid,candidates,scopeKey,pickApi])

  useEffect(() => {
    if (!open) {
      setPicking(false)
      document.body.classList.remove('shell-overlay-picking')
    }
  }, [open])

  useEffect(() => {
    const onMove = (ev: PointerEvent) => {
      const d = dragRef.current
      if (!d) return
      const dx = ev.clientX - d.ox
      const dy = ev.clientY - d.oy
      if (Math.abs(dx) + Math.abs(dy) > 4) d.moved = true
      const right = Math.max(8, Math.min(window.innerWidth - 60, d.or - dx))
      const bottom = Math.max(8, Math.min(window.innerHeight - 60, d.ob - dy))
      setPos({ right, bottom })
    }
    const onUp = () => {
      const d = dragRef.current
      if (!d) return
      dragRef.current = null
      const cur = posRef.current
      try { localStorage.setItem(FAB_POS_KEY, JSON.stringify(cur)) } catch { /* ignore */ }
      if (!d.moved) {
        if (pickingRef.current) { setPicking(false); setOpen(true); setPickHint(overlayText('finished')) }
        else {
          setActivePid(null)
          setRequestedPurpose('feedback')
          continuousPickRef.current=true
          setPickMode('region')
          setDragBox(null)
          setPickHint('')
          setOpen(true)
          setPicking(true)
        }
      }
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    return () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
    }
  }, [])

  useEffect(() => {
    const moved=()=>{visibleRegions.current=new WeakSet<object>();setMarksVisible(false);setDragBox(null)}
    window.addEventListener('scroll',moved,true)
    window.addEventListener('resize',moved)
    return ()=>{window.removeEventListener('scroll',moved,true);window.removeEventListener('resize',moved)}
  }, [])

  if (!candidates.length) return null
  return (
    <div
      className={OVERLAY_ROOT}
      data-shell-overlay="1"
      aria-live="polite"
      style={{ right: pos.right, bottom: displayBottom, left: 'auto', top: 'auto' }}
    >
      <style>{`.${OVERLAY_ROOT}{position:fixed;z-index:9400;font:13px/1.4 system-ui,sans-serif}body:has(.modal) .${OVERLAY_ROOT}{z-index:90}body:has(.mobile-sheet-backdrop) .${OVERLAY_ROOT}{z-index:-1}.${OVERLAY_ROOT} .so-fab{width:25px;height:25px;border-radius:999px;border:1px solid var(--border,#d7dee8);background:var(--card,#fff);color:var(--ink-2,#64748b);opacity:.55;box-shadow:0 2px 8px #14203314;cursor:grab;font-size:11px;font-weight:500;touch-action:none;user-select:none;transition:opacity .15s}.${OVERLAY_ROOT} .so-fab:hover,.${OVERLAY_ROOT} .so-fab:focus-visible{opacity:1}.${OVERLAY_ROOT} .so-fab:focus-visible{outline:2px solid var(--accent,#4176e6);outline-offset:3px}.${OVERLAY_ROOT} .so-fab:active{cursor:grabbing}.${OVERLAY_ROOT} .so-panel{box-sizing:border-box;position:absolute;right:0;bottom:64px;width:min(440px,calc(100vw - 40px));max-height:min(78vh,720px);overflow:auto;background:#fff;color:#142033;border:1px solid #d7dee8;border-radius:14px;box-shadow:0 16px 40px #1420332e;padding:12px}.${OVERLAY_ROOT} .so-head{display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:8px}.${OVERLAY_ROOT} .so-tabs{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px}.${OVERLAY_ROOT} .so-tab{border:1px solid #c9d3e0;background:#f7f9fc;border-radius:8px;padding:6px 10px;cursor:pointer;margin:0;font:inherit}.${OVERLAY_ROOT} .so-tab[aria-current="true"]{background:#e8f1fb;border-color:#0b6bcb}.${OVERLAY_ROOT} .so-mount{min-height:120px}.${OVERLAY_ROOT} .so-err{color:#b42318;font-size:12px;margin-top:6px}.${OVERLAY_ROOT} .so-hint{margin:0;color:var(--ink-2);font-size:12px;line-height:1.5;white-space:pre-wrap}.${OVERLAY_ROOT} .so-pick-toolbar{width:max-content;box-sizing:border-box;position:fixed;z-index:2;top:20px;left:50%;transform:translateX(-50%);display:flex;align-items:center;gap:8px;max-width:calc(100vw - 24px);flex-wrap:wrap;padding:10px 12px;background:var(--card,#fff);color:var(--ink,#202b3d);border:1px solid var(--border,#d7dee8);border-radius:12px;box-shadow:0 8px 30px #14203326}.${OVERLAY_ROOT} .so-region-surface{position:fixed;inset:0;z-index:0;touch-action:none;cursor:crosshair}.${OVERLAY_ROOT} .so-region{position:fixed;pointer-events:none;border:2px solid var(--accent,#4176e6);background:rgba(65,118,230,.08);box-sizing:border-box}.${OVERLAY_ROOT} .so-marker{position:fixed;width:26px;height:26px;border-radius:50%;background:var(--accent,#4176e6);color:#fff;border:2px solid #fff;cursor:pointer;font-size:12px}body.shell-overlay-picking{cursor:crosshair !important}`}</style>
      {picking && <div className="so-pick-toolbar" role="toolbar" aria-label={t('location')}>
        <button className="so-tab" aria-pressed={pickMode==='region'} onClick={()=>pickApi.start('region',true)}>{t('region')}</button>
        <button className="so-tab" aria-pressed={pickMode==='text'} onClick={()=>pickApi.start('text',true)}>{t('text')}</button>
        <button className="so-tab" aria-pressed={pickMode==='message'} onClick={()=>pickApi.start('message',true)}>{t('reply')}</button>
        <span>{t(pickMode==='region'?'continuousRegions':pickMode==='message'?'chooseReply':'continuousText')}</span>
        <button className="so-tab" onClick={()=>{setDragBox(null);pickApi.stop()}}>{t('viewIssues',{count:anchors.length})}</button>
      </div>}
      {picking && pickMode==='region' && <div data-shell-region-surface="1" className="so-region-surface"/>}
      {dragBox && <div className="so-region" style={{left:dragBox.x,top:dragBox.y,width:dragBox.width,height:dragBox.height}}/>}
      {open && marksVisible && anchors.map((mark,index) => mark.selection?.region && visibleRegions.current.has(mark.selection.region) && <div key={index}>
        <div className="so-region" style={{left:mark.selection.region.x,top:mark.selection.region.y,width:mark.selection.region.width,height:mark.selection.region.height}}/>
        <button className="so-marker" tabIndex={picking ? -1 : 0} style={{pointerEvents:picking ? 'none' : undefined,left:Math.max(4,Math.min(mark.selection.region.x,window.innerWidth-32)),top:Math.max(4,Math.min(mark.selection.region.y,window.innerHeight-32))}}
          aria-label={t('viewIssue',{count:index+1})} onClick={()=>pickApi.stop()}>{index+1}</button>
      </div>)}
      {open && empty && (
        <div className="so-panel" role="status" style={{ maxHeight: panelMaxHeight }}>
          <div className="so-head">
            <strong>{t('feedback')}</strong>
            <button type="button" className="so-tab" onClick={() => setOpen(false)}>{t('close')}</button>
          </div>
          <p className="so-hint">{text(reason)||choiceHint||t('noProvider')}</p>
          <div className="so-tabs" style={{ marginTop: 8 }}>
            <button type="button" className="so-tab" onClick={() => void refreshCandidates()}>{t('rediscover')}</button>
          </div>
          {error ? <div className="so-err">{text(error)}</div> : null}
        </div>
      )}
      <div className="so-panel" role="dialog" aria-label={t('unifiedFeedback')} style={{ maxHeight: panelMaxHeight, display: open && !picking && !empty ? '' : 'none' }}>
          <div className="so-head">
            <strong>{t('feedback')}</strong>
            <button type="button" className="so-tab" onClick={() => setOpen(false)}>{t('close')}</button>
          </div>
          {purposeCandidates.length > 1 ? (
            <div className="so-tabs">
              {purposeCandidates.map((c) => (
                <button
                  key={c.pluginType}
                  type="button"
                  className="so-tab"
                  aria-current={c.pluginType === effectiveActivePid}
                  onClick={() => setActivePid(c.pluginType)}
                >
                  {c.pluginType}
                </button>
              ))}
            </div>
          ) : null}
          {choiceHint ? <p className="so-hint" role="status">{choiceHint}</p> : null}
          <div className="so-tabs">
            <button type="button" className="so-tab" onClick={() => pickApi.start('region',true)}>{t(anchors.length?'continueSelect':'startSelect')}</button>
            <span style={{ fontSize: 12, color: 'var(--ink-2)' }}>{t('issueCount',{count:anchors.length})}</span>
          </div>
          {pickHint ? <p className="so-hint" role="status">{text(pickHint)}</p> : null}
          <div className="so-mount" ref={mountRef} style={{ display: effectiveActivePid ? '' : 'none' }} />
          {!effectiveActivePid && purposeCandidates.length > 1 ? <p className="so-hint">{t('chooseMount')}</p> : null}
          {error ? <div className="so-err">{text(error)}</div> : null}
      </div>
      {!mobile && <button
        type="button"
        className="so-fab"
        title={t(picking?'viewSelected':open?'continuePosition':'startPosition')}
        aria-label={t('unifiedFeedback')}
        aria-expanded={open}
        onPointerDown={(ev) => {
          if (ev.button !== 0) return
          ev.preventDefault()
          try { (ev.currentTarget as HTMLElement).setPointerCapture(ev.pointerId) } catch { /* ignore */ }
          dragRef.current = {
            ox: ev.clientX,
            oy: ev.clientY,
            or: pos.right,
            ob: displayBottom,
            moved: false,
          }
        }}
      >
        {t('fab')}
      </button>}
    </div>
  )
}

export { selectOverlayPlugins }
