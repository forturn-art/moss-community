import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'

export interface ContextActionItem {
  id: string
  label: string
  icon: ReactNode
  danger?: boolean
  disabled?: boolean
  onSelect: () => void
  /** Optional one-level flyout. Items without it keep the original flat path. */
  submenu?: (() => ContextActionItem[]) | ContextActionItem[]
  /** Mark a flyout entry as currently applied; only used inside a flyout. */
  checked?: boolean
  /** Separate the entry from the ones above it; only used inside a flyout. */
  separated?: boolean
  /** Action-style flyout entry (no check state); only used inside a flyout. */
  action?: boolean
}

export function isContextActionKey(event: Pick<KeyboardEvent, 'key' | 'shiftKey'>): boolean {
  return event.key === 'ContextMenu' || (event.key === 'F10' && event.shiftKey)
}

export function nextMenuFocusIndex(current: number, count: number, key: string): number {
  if (count <= 0) return -1
  if (key === 'Home') return 0
  if (key === 'End') return count - 1
  if (key === 'ArrowDown') return (current + 1 + count) % count
  if (key === 'ArrowUp') return (current - 1 + count) % count
  return current
}

// Flyout styles live inline so the shipped stylesheet (and its size budget) is unchanged.
const FLYOUT: CSSProperties = {
  position: 'fixed', zIndex: 1201, width: 224, maxWidth: 'calc(100vw - 16px)',
  maxHeight: 'min(360px, calc(100vh - 16px))', overflow: 'auto', padding: 5,
  border: '1px solid var(--border)', borderRadius: 9, background: 'var(--card)',
  boxShadow: '0 8px 24px rgba(16,24,40,.14)',
}
const CARET: CSSProperties = { flex: '0 0 auto', width: 11, height: 11, marginLeft: 'auto', opacity: .65 }
const CHECK: CSSProperties = { flex: '0 0 auto', width: 13, height: 13, marginLeft: 'auto', color: 'var(--accent)' }

type FlyoutState = { parentId: string; items: ContextActionItem[]; top: number; left: number; width?: number; stacked?: boolean; moveFocus?: boolean }

export function ContextActionMenu({ x, y, items, onClose, returnFocus }: {
  x: number
  y: number
  items: ContextActionItem[]
  onClose: () => void
  returnFocus?: HTMLElement | null
}) {
  const root = useRef<HTMLDivElement | null>(null)
  const focused = useRef(false)
  const [flyout, setFlyout] = useState<FlyoutState | null>(null)
  const flyoutRef = useRef<HTMLDivElement | null>(null)
  const onCloseRef = useRef(onClose)
  const returnFocusRef = useRef(returnFocus)
  onCloseRef.current = onClose
  returnFocusRef.current = returnFocus

  // Synchronously move focus into the flyout on mount (no rAF race): keyboard
  // users can press ArrowDown/Enter immediately after ArrowRight. (D1)
  useLayoutEffect(() => {
    if (flyout?.moveFocus) flyoutRef.current?.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus()
  }, [flyout?.parentId])
  useEffect(() => {
    const first = root.current?.querySelector<HTMLButtonElement>('button:not(:disabled)')
    first?.focus()
    const outside = (event: PointerEvent) => {
      const target = event.target as Node
      if (root.current && !root.current.contains(target)
          && !(flyoutRef.current && flyoutRef.current.contains(target))) onCloseRef.current()
    }
    document.addEventListener('pointerdown', outside)
    return () => {
      document.removeEventListener('pointerdown', outside)
      if (focused.current) returnFocusRef.current?.focus()
    }
  }, [])
  const width = 224
  // Cap the menu height to the viewport so it can never grow taller than the
  // screen (keeps the flyout placeable next to it on short viewports).
  const MAX_MENU_HEIGHT = Math.max(160, window.innerHeight - 16)
  const menuHeight = Math.min(items.length * 40 + 12, 360, MAX_MENU_HEIGHT)
  const left = Math.max(8, Math.min(x, window.innerWidth - width - 8))
  const top = Math.max(8, Math.min(y, window.innerHeight - menuHeight - 8))

  // D5: place the flyout beside the menu. Preferred: fully to the right, then
  // fully to the left. On very narrow viewports (neither side fits) we keep the
  // flyout inside the viewport and align it to the parent row.
  const flyoutPlacement = (() => {
    const gap = 6, edge = 8, minW = 132
    const maxRight = window.innerWidth - edge
    const rightSpace = maxRight - (left + width + gap)
    const leftSpace = left - gap - edge
    if (rightSpace >= width) return { left: left + width + gap, width }
    if (leftSpace >= width) return { left: left - width - gap, width }
    const space = Math.max(rightSpace, leftSpace)
    if (space >= minW) {
      const w = Math.max(minW, Math.min(width, space))
      return rightSpace >= leftSpace
        ? { left: Math.min(left + width + gap, maxRight - w), width: w }
        : { left: Math.max(edge, left - gap - w), width: w }
    }
    // Fallback: full-width inside the viewport, pinned to the parent row.
    const w = Math.min(width, window.innerWidth - edge * 2)
    return { left: Math.max(edge, Math.min(left, maxRight - w)), width: w }
  })()
  // D4: estimate flyout height and clamp its top into the viewport, keeping the
  // item aligned with its parent whenever possible.
  const clampFlyoutTop = (desired: number, rowCount: number) => {
    const height = Math.min(rowCount * 40 + 12, 360)
    return Math.max(8, Math.min(desired, window.innerHeight - height - 8))
  }

  const openFlyout = (item: ContextActionItem, index: number, moveFocus = false) => {
    const rows = typeof item.submenu === 'function' ? item.submenu() : (item.submenu ?? [])
    const button = root.current?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')[index]
    const desiredTop = top + (button ? button.offsetTop - 5 : 0)
    setFlyout({ parentId: item.id, items: rows, top: clampFlyoutTop(desiredTop, rows.length), left: flyoutPlacement.left, width: flyoutPlacement.width, moveFocus })
  }
  // D2: always return focus to the parent row when the flyout closes, whether
  // the focus was inside the flyout or on a hovered sibling row.
  const closeFlyout = (focusParent = true) => {
    const parent = root.current?.querySelector<HTMLButtonElement>(`button[data-item-id="${flyout?.parentId}"]`)
    setFlyout(null)
    if (focusParent) parent?.focus()
  }

  // Main menu keyboard: unchanged for flat items.
  const onMainKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const buttons = [...(root.current?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') ?? [])]
    const current = buttons.indexOf(document.activeElement as HTMLButtonElement)
    if (event.key === 'Escape' && flyout) {
      event.preventDefault(); event.stopPropagation(); closeFlyout(); return
    }
    if (event.key === 'ArrowRight' && !flyout) {
      const id = (document.activeElement as HTMLElement | null)?.dataset?.itemId
      const openable = items.find(item => item.id === id && item.submenu && !item.disabled)
      if (openable) { event.preventDefault(); event.stopPropagation(); openFlyout(openable, current, true); return }
    }
    if (event.key === 'ArrowLeft' && flyout) {
      event.preventDefault(); event.stopPropagation(); closeFlyout(); return
    }
    if (flyout && ['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
      // D3: reuse the same cyclic index helper as the flyout handler, starting
      // from the CURRENT focused row rather than always jumping to row 0.
      event.preventDefault(); event.stopPropagation()
      const rows = [...(flyoutRef.current?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') ?? [])]
      const cur = rows.indexOf(document.activeElement as HTMLButtonElement)
      rows[nextMenuFocusIndex(Math.max(0, cur), rows.length, event.key)]?.focus()
      return
    }
    if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
      event.preventDefault()
      buttons[nextMenuFocusIndex(current, buttons.length, event.key)]?.focus()
    } else if (event.key === 'Escape') {
      event.preventDefault(); focused.current = true; onClose(); returnFocus?.focus()
    }
  }
  const onFlyoutKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const buttons = [...(flyoutRef.current?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') ?? [])]
    const current = buttons.indexOf(document.activeElement as HTMLButtonElement)
    if (event.key === 'Escape' || event.key === 'ArrowLeft') {
      event.preventDefault(); event.stopPropagation(); closeFlyout(); return
    }
    if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
      event.preventDefault()
      buttons[nextMenuFocusIndex(current, buttons.length, event.key)]?.focus()
    }
  }
  const runFlyout = (action: () => void) => {
    focused.current = true; action(); setFlyout(null); onClose(); returnFocus?.focus()
  }

  return (
    <>
    <div ref={root} className="context-action-menu" style={{ left, top, maxHeight: MAX_MENU_HEIGHT }} role="menu" onKeyDown={onMainKeyDown} onClick={(event) => event.stopPropagation()}>
      {items.map((item, index) => <button
        key={item.id}
        type="button"
        role="menuitem"
        data-item-id={item.id}
        disabled={item.disabled}
        aria-haspopup={item.submenu ? 'menu' : undefined}
        aria-expanded={item.submenu ? flyout?.parentId === item.id : undefined}
        className={`context-action${item.danger ? ' danger' : ''}`}
        style={flyout?.parentId === item.id && item.submenu
          ? { background: 'var(--accent)', color: '#fff' } : undefined}
        onMouseEnter={(event) => {
          // D2: keep focus on a real menu item whenever hover changes the flyout.
          if (item.submenu) {
            if (flyout?.parentId !== item.id) {
              const focusWasInFlyout = !!document.activeElement && !!flyoutRef.current?.contains(document.activeElement)
              openFlyout(item, index, focusWasInFlyout)
            }
          } else if (flyout) {
            setFlyout(null)
            ;(event?.currentTarget as HTMLButtonElement)?.focus()
          }
        }}
        onClick={() => {
          if (item.submenu) { openFlyout(item, index, true); return }
          focused.current = true; item.onSelect(); onClose(); returnFocus?.focus()
        }}
      >{item.icon}<span>{item.label}</span>{item.submenu && <svg style={CARET} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg>}</button>)}
    </div>
    {flyout && <div ref={flyoutRef} style={{ ...FLYOUT, top: flyout.top, left: flyout.left, width: flyout.width || 224 }} role="menu" onKeyDown={onFlyoutKeyDown} onClick={(event) => event.stopPropagation()}>
      {flyout.items.map((item, index) => <span key={item.id} style={item.separated && index === 0 ? undefined : (item.separated ? { display: 'block', marginTop: 3, paddingTop: 3, borderTop: '1px solid var(--border-soft)' } : { display: 'block' })}>
        <button
          type="button"
          role={item.action ? 'menuitem' : 'menuitemcheckbox'}
          aria-checked={item.action ? undefined : item.checked}
          disabled={item.disabled}
          className={`context-action${item.danger ? ' danger' : ''}`}
          style={item.checked ? { fontWeight: 600 } : undefined}
          onClick={() => runFlyout(item.onSelect)}
        >{item.icon}<span>{item.label}</span>{item.checked && <svg style={CHECK} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m5 13 4 4L19 7"/></svg>}</button>
      </span>)}
    </div>}
    </>
  )
}
