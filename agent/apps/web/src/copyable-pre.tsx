import { useEffect, useRef, useState, type ComponentPropsWithoutRef } from 'react'
import { copyText } from './clipboard'
import './copyable-pre.css'
import {useUiMessages} from '../../../packages/dsh-ui/localization.tsx'

/** A single block owns its feedback; the copied text is read only on a user gesture. */
export function CopyablePre({ children, node: _node, ...props }: ComponentPropsWithoutRef<'pre'> & { node?: unknown }) {
  const t = useUiMessages()
  const pre = useRef<HTMLPreElement>(null)
  const alive = useRef(true)
  const pending = useRef(false)
  const timer = useRef<ReturnType<typeof setTimeout>>()
  const [status, setStatus] = useState('')
  const [copied, setCopied] = useState(false)
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false; clearTimeout(timer.current) }
  }, [])
  async function copy() {
    if (pending.current || !pre.current) return
    pending.current = true
    const text = pre.current.textContent || ''
    clearTimeout(timer.current)
    setCopied(false)
    setStatus('')
    let ok = false
    try { ok = await copyText(text) } catch { /* The failure path remains manual and local. */ }
    pending.current = false
    if (!alive.current) return
    setCopied(ok)
    if (ok) {
      setStatus('copy.done')
      timer.current = setTimeout(() => { if (alive.current) { setCopied(false); setStatus('') } }, 1800)
    } else {
      let selected = false
      try {
        const selection = window.getSelection()
        if (selection && pre.current) {
          pre.current.focus({ preventScroll: true })
          const range = document.createRange()
          range.selectNodeContents(pre.current)
          selection.removeAllRanges()
          selection.addRange(range)
          selected = true
        }
      } catch { /* Selection can also be restricted; keep the message accurate. */ }
      setStatus(selected ? 'copy.failedSelected' : 'copy.failedManual')
    }
  }
  return <div className="copyable-block">
    <button type="button" className="copyable-block-button" aria-label={t('copy.block.aria')} onClick={() => void copy()}>{t(copied ? 'copy.done' : 'copy.action')}</button>
    <pre {...props} dir={props.dir ?? 'auto'} ref={pre} tabIndex={props.tabIndex ?? -1}>{children}</pre>
    <span className={status.startsWith('copy.failed') ? 'copyable-block-error' : 'copyable-block-status'} role="status" aria-live="polite" aria-atomic="true">{status ? t(status) : ''}</span>
  </div>
}
