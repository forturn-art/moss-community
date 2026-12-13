import './conversation-list.css'
import { useEffect, useMemo, useState } from 'react'
import { getToken } from './auth'
import { ConversationListResponseError, fetchConversationPage, type ConversationCategory, type ConversationRow } from './conversation-api'
import { StateDot } from './state-dot'
import { localizationHost } from './localization/browser'
import { CONVERSATION_LIST_BASE, registerConversationList } from './localization/conversation-list.mjs'
import { usePlatformMessages } from './localization/useLocalization'

const PAGE_LIMITS = [25, 50, 100]
const ALL_CATEGORIES: ConversationCategory[] = ['recent', 'unfiled', 'archived', 'unread', 'pinned']
type ListFailure = { key: string } | { original: string }

export { conversationCategories } from './navigation-contract'

export function readConversationListLocation(allowed: ConversationCategory[], search = window.location.search) {
  const params = new URLSearchParams(search)
  const rawCategory = params.get('category') as ConversationCategory | null
  const rawLimit = params.has('limit') ? Number(params.get('limit')) : 50
  return {
    category: rawCategory && allowed.includes(rawCategory) ? rawCategory : allowed[0],
    query: (params.get('q') || '').slice(0, 200),
    cursor: params.get('cursor')?.slice(0, 4096) || null,
    limit: PAGE_LIMITS.includes(rawLimit) ? rawLimit : 50,
  }
}

function writeLocation(route: {category: ConversationCategory; query: string; cursor: string | null; limit: number}) {
  const params = new URLSearchParams(window.location.search)
  params.delete('share')
  params.set('category', route.category)
  if (route.query.trim()) params.set('q', route.query.trim()); else params.delete('q')
  if (route.cursor) params.set('cursor', route.cursor); else params.delete('cursor')
  params.set('limit', String(route.limit))
  window.history.replaceState(window.history.state, '', `${window.location.pathname}?${params}${window.location.hash}`)
}

function authorizedRequest(input: RequestInfo | URL, init?: RequestInit) {
  const token = getToken()
  const headers = new Headers(init?.headers)
  if (token) headers.set('Authorization', `Bearer ${token}`)
  return fetch(input, { ...init, headers })
}

export function ConversationListPage({ accountKey, categories, onSelect }: {
  accountKey: string
  categories: ConversationCategory[]
  onSelect: (id: string) => void
}) {
  const text = usePlatformMessages('platform.conversation-list', CONVERSATION_LIST_BASE, registerConversationList)
  const { formatDate, formatNumber } = localizationHost.client
  const allowed: ConversationCategory[] = useMemo(() => categories.length ? categories.filter(item => ALL_CATEGORIES.includes(item)) : ['recent'], [categories])
  const [initial] = useState(() => readConversationListLocation(allowed))
  const [category, setCategory] = useState<ConversationCategory>(initial.category)
  const [query, setQuery] = useState(initial.query)
  const [cursor, setCursor] = useState<string | null>(initial.cursor)
  const [limit, setLimit] = useState(initial.limit)
  const [previousCursors, setPreviousCursors] = useState<(string | null)[]>([])
  const [rows, setRows] = useState<ConversationRow[]>([])
  const [nextCursor, setNextCursor] = useState<string | null>(null)
  const [hasMore, setHasMore] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<ListFailure | null>(null)
  const error = failure && ('key' in failure ? text(failure.key) : failure.original)
  const [refreshKey, setRefreshKey] = useState(0)

  useEffect(() => {
    if (!allowed.includes(category)) {
      setCategory(allowed[0] || 'recent')
      setCursor(null)
      setPreviousCursors([])
    }
  }, [allowed, category])

  useEffect(() => {
    writeLocation({ category, query, cursor, limit })
  }, [category, query, cursor, limit])

  useEffect(() => {
    const controller = new AbortController()
    const route = { category, q: query, cursor, limit, signal: controller.signal }
    const timer = window.setTimeout(async () => {
      setBusy(true); setFailure(null); setRows([]); setNextCursor(null); setHasMore(false)
      try {
        const page = await fetchConversationPage(authorizedRequest, route)
        if (controller.signal.aborted) return
        setRows(page.items); setNextCursor(page.next_cursor); setHasMore(page.has_more)
      } catch (caught) {
        if (controller.signal.aborted) return
        if (caught instanceof ConversationListResponseError) setFailure({ key: caught.messageKey })
        else setFailure(caught instanceof Error ? { original: caught.message } : { key: 'error.loadFailed' })
      } finally { if (!controller.signal.aborted) setBusy(false) }
    }, 120)
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [accountKey, category, query, cursor, limit, refreshKey])

  const chooseCategory = (next: ConversationCategory) => {
    if (next === category) return
    setCategory(next); setCursor(null); setPreviousCursors([])
  }
  const changeQuery = (next: string) => {
    setQuery(next.slice(0, 200)); setCursor(null); setPreviousCursors([])
  }
  const nextPage = () => {
    if (busy || !hasMore || !nextCursor) return
    setPreviousCursors(previous => [...previous, cursor])
    setCursor(nextCursor)
  }
  const previousPage = () => {
    if (busy || !previousCursors.length) return
    const next = previousCursors[previousCursors.length - 1]
    setPreviousCursors(previous => previous.slice(0, -1))
    setCursor(next)
  }

  return <section className="conversation-list-page" aria-label={text('page.title')}>
    <div className="conversation-list-toolbar">
      <div className="conversation-list-categories" role="tablist" aria-label={text('category.label')}>
        {allowed.map(item => <button type="button" role="tab" aria-selected={category === item} key={item} onClick={() => chooseCategory(item)}>{text(`category.${item}`)}</button>)}
      </div>
      <div className="conversation-list-tools">
        <label className="conversation-list-search"><span>{text('search.label')}</span><input dir="auto" value={query} maxLength={200} onChange={event => changeQuery(event.target.value)} placeholder={text('search.placeholder')} /></label>
        <label className="conversation-list-limit"><span>{text('page.size')}</span>
          <select value={limit} onChange={event => { setLimit(Number(event.target.value)); setCursor(null); setPreviousCursors([]) }}>
            {PAGE_LIMITS.map(count => <option key={count} value={count}>{formatNumber(count)}</option>)}
          </select>
        </label>
      </div>
    </div>
    {error && <div className="conversation-list-error" role="alert"><span dir="auto">{error}</span><button type="button" className="btn sm" onClick={() => setRefreshKey(key => key + 1)}>{text('action.retry')}</button></div>}
    <div className="conversation-list-results" aria-busy={busy}>
      {rows.map(row => {
        const activeRound = row.turn_busy === true || row.status === 'thinking'
        const timestamp = row.updated_at || row.created_at || ''
        const date = Date.parse(timestamp)
        const validDate = Number.isFinite(date)
        return <button type="button" className="conversation-list-row" key={row.id} onClick={() => onSelect(row.id)}>
        <span className="conversation-list-state" aria-label={activeRound ? text('row.running') : row.unread ? text('category.unread') : row.pinned ? text('row.pinned') : ''}>
          {activeRound ? <StateDot state="ongoing" /> : row.unread ? <i className="conversation-unread-dot" aria-hidden="true" /> : row.pinned ? <span aria-hidden="true">⌖</span> : null}
        </span>
        <span className="conversation-list-title" dir="auto">{row.name}</span>
        <span className="conversation-list-project" dir="auto">{row.project_name || text(row.project ? 'row.project' : 'category.unfiled')}</span>
        <time dir="auto" dateTime={validDate ? timestamp : undefined}>{validDate ? formatDate(date, { dateStyle: 'medium', timeStyle: 'short' }) : timestamp}</time>
      </button>})}
      {!busy && !error && rows.length === 0 && <p className="conversation-list-empty">{text('page.empty')}</p>}
      {busy && rows.length === 0 && <p role="status" className="conversation-list-empty">{text('page.loading')}</p>}
    </div>
    <div className="conversation-list-pagination">
      <button type="button" className="btn sm" disabled={busy || !previousCursors.length} onClick={previousPage}>{text('page.previous')}</button>
      <button type="button" className="btn sm" disabled={busy || !hasMore || !nextCursor} onClick={nextPage}>{text(busy ? 'page.loading' : 'page.next')}</button>
    </div>
  </section>
}
