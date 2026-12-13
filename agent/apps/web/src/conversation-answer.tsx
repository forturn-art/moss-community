import { useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { markdownTableComponents } from './markdown-table'
import { deliveryGaps, safeSourceUrl, type AnswerQuote } from './conversation-delivery'
import { useDocumentActions } from './document-open-context'
import './conversation-answer.css'

type SelectionDraft = { text: string; answer: string; scopeKey: string; left: number; top: number }

export function ConversationAnswer({ answer, scopeKey, messageId, gfm = true, selectable = true, onQuote }: {
  answer: string; scopeKey: string; messageId?: string; gfm?: boolean; selectable?: boolean
  onQuote?: (quote: AnswerQuote) => void
}) {
  const body = useRef<HTMLDivElement>(null)
  const actions = useRef<HTMLDivElement>(null)
  const [picked, setPicked] = useState<SelectionDraft | null>(null)
  const current = picked && picked.answer === answer && picked.scopeKey === scopeKey && selectable ? picked : null
  const readSelection = (): SelectionDraft | null => {
    if (!selectable || !messageId || !onQuote || !body.current) return null
    const selection = window.getSelection()
    const range = selection?.rangeCount === 1 && !selection.isCollapsed ? selection.getRangeAt(0) : null
    if (!range || !body.current.contains(range.startContainer) || !body.current.contains(range.endContainer)
      || [...body.current.querySelectorAll('button,input,textarea,select,[data-no-quote]')].some(node => range.intersectsNode(node))) {
      return null
    }
    const text = selection!.toString().trim()
    if (!text) return null
    const rect = range.getBoundingClientRect()
    return { text, answer, scopeKey, left: Math.max(8, Math.min(rect.left, window.innerWidth - 270)), top: Math.max(8, Math.min(rect.bottom + 8, window.innerHeight - 56)) }
  }
  const capture = () => {
    const next = readSelection()
    setPicked(previous => previous?.text === next?.text && previous?.answer === next?.answer
      && previous?.scopeKey === next?.scopeKey && previous?.left === next?.left && previous?.top === next?.top ? previous : next)
  }
  useEffect(() => {
    setPicked(null)
    const selection = window.getSelection()
    if (selection?.rangeCount && body.current?.contains(selection.getRangeAt(0).startContainer)) selection.removeAllRanges()
    if (!selectable || !messageId || !onQuote) return
    document.addEventListener('selectionchange', capture)
    return () => document.removeEventListener('selectionchange', capture)
  }, [answer, scopeKey, messageId, selectable])
  useEffect(() => {
    if (!picked) return
    const dismiss = (event: Event) => {
      if (actions.current?.contains(event.target as Node)) return
      setPicked(null)
    }
    const keyboard = (event: KeyboardEvent) => { if (event.key === 'Escape') setPicked(null) }
    document.addEventListener('pointerdown', dismiss)
    document.addEventListener('keydown', keyboard)
    window.addEventListener('resize', dismiss)
    window.addEventListener('scroll', dismiss, true)
    return () => {
      document.removeEventListener('pointerdown', dismiss)
      document.removeEventListener('keydown', keyboard)
      window.removeEventListener('resize', dismiss)
      window.removeEventListener('scroll', dismiss, true)
    }
  }, [picked])
  const quote = (intent: AnswerQuote['intent']) => {
    const latest = readSelection()
    if (!current || !latest || !messageId) { setPicked(null); return }
    onQuote?.({ text: latest.text, answer, scopeKey, messageId, intent })
    setPicked(null)
    window.getSelection()?.removeAllRanges()
  }
  return <div className="conversation-answer" tabIndex={-1} id={messageId ? `answer-${encodeURIComponent(messageId)}` : undefined}>
    <div className="md answer-prose" ref={body} onMouseUp={capture} onKeyUp={event => { if (event.key !== 'Escape') capture() }} onTouchEnd={capture}>
      <ReactMarkdown components={markdownTableComponents} remarkPlugins={gfm ? [remarkGfm] : []}>{answer}</ReactMarkdown>
    </div>
    {current && <div className="answer-selection-actions" ref={actions} role="group" aria-label="使用选中文字" style={{ left: current.left, top: current.top }}>
      <button type="button" onMouseDown={event => event.preventDefault()} onClick={() => quote('ask')}>引用追问</button>
      <button type="button" onMouseDown={event => event.preventDefault()} onClick={() => quote('revise')}>修改这段</button>
      <button type="button" className="answer-selection-close" aria-label="关闭选区操作" onClick={() => setPicked(null)}>×</button>
    </div>}
  </div>
}

type Source = { key: string; title: string; kind: 'file' | 'web'; url?: string; fileId?: string; description: string; snippet?: string }
function sourcesFrom(output: Record<string, any>): Source[] {
  const sources: Source[] = []
  const seen = new Set<string>()
  for (const row of Array.isArray(output.web_sources) ? output.web_sources : []) {
    const url = safeSourceUrl(row?.url)
    if (!url || seen.has(url)) continue
    seen.add(url)
    sources.push({ key: `web:${url}`, kind: 'web', url, title: typeof row.title === 'string' && row.title.trim() ? row.title : new URL(url).hostname,
      description: `${row.kind === 'extracted_text' ? '已提取网页内容' : '搜索摘要 · 尚未核对全文'} · ${new URL(url).hostname}`,
      snippet: typeof row.snippet === 'string' ? row.snippet : undefined })
  }
  for (const row of Array.isArray(output.read_sources) ? output.read_sources : []) {
    if (!row || typeof row.file_id !== 'string' || !row.file_id || seen.has(`file:${row.file_id}`)) continue
    seen.add(`file:${row.file_id}`)
    const count = (value: unknown) => typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value.toLocaleString() : '未记录'
    const covered = typeof row.total_pages === 'number' ? `已覆盖 ${count(row.covered_pages)} / ${count(row.total_pages)} 页文字` : `已读 ${count(row.covered_characters)} / ${count(row.total_characters)} 字`
    sources.push({ key: `file:${row.file_id}`, kind: 'file', fileId: row.file_id, title: typeof row.name === 'string' && row.name ? row.name : '参考文件',
      description: `${covered} · ${row.complete === true ? '可抽取文本已覆盖' : '仍有未读内容'}` })
  }
  return sources
}

/** Read the public receipt in place. Opening a file still goes through the authenticated workspace. */
export function ConversationSources({ output, scopeKey, onOpenFile }: {
  output: Record<string, any>; scopeKey: string; onOpenFile?: (file: { id: string; name: string }) => void
}) {
  const openUrl = useDocumentActions()?.openUrl
  const sources = sourcesFrom(output)
  const [selected, setSelected] = useState<{ key: string; scope: string } | null>(null)
  const trigger = useRef<HTMLButtonElement | null>(null)
  const detail = useRef<HTMLDivElement>(null)
  const active = selected?.scope === scopeKey ? sources.find(source => source.key === selected.key) : undefined
  const gaps = deliveryGaps(output)
  useEffect(() => { if (active) detail.current?.focus({ preventScroll: true }) }, [active?.key])
  const close = () => { setSelected(null); trigger.current?.focus({ preventScroll: true }) }
  if (!sources.length && !gaps.length) return null
  return <aside className="answer-evidence" aria-label="回答依据与范围">
    {sources.length > 0 && <div className="answer-sources-row"><span className="answer-sources-label">参考资料 <span>{sources.length}</span></span>
      <div className="answer-source-links">{sources.map(source => <button key={source.key} type="button" className={active?.key === source.key ? 'active' : ''} aria-label={`查看来源：${source.title}`} aria-expanded={active?.key === source.key} onClick={event => { trigger.current = event.currentTarget; setSelected({ key: source.key, scope: scopeKey }) }}>
        <span aria-hidden="true">{source.kind === 'web' ? '↗' : '▤'}</span><span>{source.title}</span>
      </button>)}</div>
    </div>}
    {active && <div className="answer-source-detail" ref={detail} tabIndex={-1} onKeyDown={event => { if (event.key === 'Escape') { event.preventDefault(); close() } }}>
      <div className="answer-source-heading"><strong>{active.title}</strong><button type="button" onClick={close}>返回答案</button></div>
      <p className="answer-source-description">{active.description}</p>
      {active.snippet && <p>{active.snippet}</p>}
      {active.url && openUrl && <button type="button" className="answer-source-open" onClick={()=>openUrl(active.url!)}>在右侧打开网页</button>}
      {active.url && <a href={active.url} target="_blank" rel="noopener noreferrer">打开原网页 <span aria-hidden="true">↗</span></a>}
      {active.fileId && onOpenFile && <button type="button" className="answer-source-open" onClick={() => onOpenFile({ id: active.fileId!, name: active.title })}>打开原文件</button>}
    </div>}
    {gaps.length > 0 && <div className="answer-boundaries"><span>待核对</span><ul>{gaps.map(gap => <li key={gap}>{gap}</li>)}</ul></div>}
  </aside>
}
