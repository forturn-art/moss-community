import { useEffect, useRef, type ReactNode, type RefObject } from 'react'

/** Floating menus only: native content disclosures keep their normal behavior. */
export function useDismissiblePopup(ref: RefObject<HTMLElement>, isOpen: () => boolean, onDismiss: (reason: 'outside' | 'escape') => void) {
  const current = useRef({ isOpen, onDismiss })
  current.current = { isOpen, onDismiss }
  useEffect(() => {
    const doc = ref.current?.ownerDocument
    if (!doc) return
    const outside = (event: PointerEvent) => {
      const root = ref.current
      if (root && current.current.isOpen() && !root.contains(event.target as Node) && !event.composedPath().includes(root)) current.current.onDismiss('outside')
    }
    const keydown = (event: KeyboardEvent) => {
      if (ref.current && current.current.isOpen() && event.key === 'Escape' && !event.isComposing) {
        event.preventDefault(); event.stopPropagation(); current.current.onDismiss('escape')
      }
    }
    doc.addEventListener('pointerdown', outside, true)
    doc.addEventListener('keydown', keydown, true)
    return () => { doc.removeEventListener('pointerdown', outside, true); doc.removeEventListener('keydown', keydown, true) }
  }, [ref])
}

export function DismissibleMenu({ summary, children, className }: { summary: ReactNode; children: ReactNode; className?: string }) {
  const ref = useRef<HTMLDetailsElement>(null)
  useDismissiblePopup(ref, () => !!ref.current?.open, reason => {
    ref.current?.removeAttribute('open')
    if (reason === 'escape') ref.current?.querySelector('summary')?.focus()
  })
  return <details ref={ref} className={className}><summary className="btn">{summary}</summary>{children}</details>
}

