import {useEffect, useRef, useState} from 'react'
import {getAccount, getToken} from './auth'
import {useDialog} from './dialog'
import {API, jfetch} from './view-request'
import {writeConversationDraftSnapshot} from './conversation-draft'
import {localizationHost} from './localization/browser'
import {CONVERSATION_LIST_BASE, registerConversationList} from './localization/conversation-list.mjs'
import {usePlatformMessages} from './localization/useLocalization'
import './conversation-management.css'

type Request = (url: string, init?: RequestInit) => Promise<any>
type Category = 'all' | 'recent' | 'archived'
type ManagedConversation = {id: string; name: string; archived: boolean; status: string; updated_at: string; size_bytes: number; message_count: number; turn_busy?: boolean}
type ManagementPage = {items: ManagedConversation[]; summary: {count: number; size_bytes: number}; filtered_count: number; next_cursor: string | null; has_more: boolean; usage_basis: 'record_payload_utf8_v1'}
const size = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0

type ManagementErrorKey = 'history.error.incomplete' | 'history.error.restore' | 'history.error.delete'
class ManagementError extends Error {
  constructor(readonly key: ManagementErrorKey) {
    super(CONVERSATION_LIST_BASE[key])
  }
}
type ManagementNotice = { released: number } | { restored: true }
const categoryKeys = {all: 'history.all', recent: 'history.notArchived', archived: 'category.archived'} as const

export function formatConversationBytes(
  value: number,
  format = (amount: number, fractionDigits: number) => amount.toFixed(fractionDigits),
  noValue = '未记录',
): string {
  if (!size(value)) return noValue
  if (value < 1024) return `${format(value, 0)} B`
  if (value < 1024 ** 2) return `${format(value / 1024, 1)} KB`
  if (value < 1024 ** 3) return `${format(value / 1024 ** 2, 1)} MB`
  return `${format(value / 1024 ** 3, 2)} GB`
}

export async function loadManagedConversations(request: Request, {category = 'all', query = '', cursor = ''}: {category?: Category; query?: string; cursor?: string} = {}, signal?: AbortSignal): Promise<ManagementPage> {
  const params = new URLSearchParams({management: 'true', category, limit: '20'})
  if (query.trim()) params.set('q', query.trim())
  if (cursor) params.set('cursor', cursor)
  const result = await request(`${API}/conversations/page?${params}`, {signal, cache: 'no-store'})
  if (!result || result.usage_basis !== 'record_payload_utf8_v1' || !Array.isArray(result.items) || result.items.length > 20 ||
      !size(result.summary?.count) || !size(result.summary?.size_bytes) || !size(result.filtered_count) ||
      typeof result.has_more !== 'boolean' || !(result.next_cursor === null || typeof result.next_cursor === 'string') ||
      result.has_more && !result.next_cursor ||
      result.items.some((row: any) => !row || typeof row.id !== 'string' || !row.id || typeof row.name !== 'string' || typeof row.archived !== 'boolean' || !size(row.size_bytes) || !size(row.message_count))) {
    throw new ManagementError('history.error.incomplete')
  }
  return result
}

export async function restoreManagedConversation(request: Request, id: string) {
  const result = await request(`${API}/conversations/${encodeURIComponent(id)}/archive`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({archived: false})})
  if (result?.id !== id || result.archived !== false) throw new ManagementError('history.error.restore')
}

export async function permanentlyDeleteConversation(request: Request, id: string) {
  const result = await request(`${API}/conversations/${encodeURIComponent(id)}?permanent=true`, {method: 'DELETE'})
  if (result?.ok !== true || !size(result.released_bytes) || result.usage_basis !== 'record_payload_utf8_v1') {
    throw new ManagementError('history.error.delete')
  }
  return result.released_bytes as number
}

function identityKey(generation: number) {
  const account = getAccount()
  return JSON.stringify([account?.tenant_id, account?.id, getToken(), generation])
}
function lastUsed(value: string, noValue: string) {
  const time = Date.parse(value)
  return Number.isFinite(time) ? localizationHost.client.formatDate(time, {
    timeZone: 'Asia/Shanghai', hour12: false,
    year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric', second: 'numeric',
  }) : noValue
}

export default function ConversationManagement(props: {authGenerationRef?: {current: number}}) {
  return <ManagedConversations key={identityKey(props.authGenerationRef?.current ?? 0)} {...props}/>
}

function ManagedConversations({authGenerationRef}: {authGenerationRef?: {current: number}}) {
  const {confirm} = useDialog()
  const text = usePlatformMessages('platform.conversation-list', CONVERSATION_LIST_BASE, registerConversationList)
  const {formatNumber} = localizationHost.client
  const noValue = text('history.unrecorded')
  const displayBytes = (value: number) => formatConversationBytes(value, (amount, fractionDigits) =>
    formatNumber(amount, {minimumFractionDigits: fractionDigits, maximumFractionDigits: fractionDigits}), noValue)
  const identity = identityKey(authGenerationRef?.current ?? 0)
  const [category, setCategory] = useState<Category>('all')
  const [search, setSearch] = useState(''), [query, setQuery] = useState('')
  const [cursors, setCursors] = useState<string[]>([''])
  const [reload, setReload] = useState(0)
  const [data, setData] = useState<ManagementPage | null>(null)
  const [loading, setLoading] = useState(false), [actionId, setActionId] = useState('')
  const [error, setError] = useState<Error | string>('')
  const [notice, setNotice] = useState<ManagementNotice | null>(null)
  const mounted = useRef(false), actionPending = useRef(false)
  const pageKey = JSON.stringify([identity, category, query, cursors[cursors.length - 1], reload])
  const liveKey = useRef(pageKey); liveKey.current = pageKey
  const currentIdentity = (expected: string) => mounted.current && identityKey(authGenerationRef?.current ?? 0) === expected
  useEffect(() => {mounted.current = true; return () => {mounted.current = false}}, [])
  useEffect(() => {
    setData(null); setSearch(''); setQuery(''); setCursors(['']); setCategory('all'); setError(''); setNotice(null)
  }, [identity])
  useEffect(() => {
    const controller = new AbortController(), source = identity, expectedKey = pageKey, token = getToken()
    const current = () => !controller.signal.aborted && currentIdentity(source) && liveKey.current === expectedKey
    setData(null); setLoading(true); setError('')
    const request: Request = (url, init) => jfetch(url, {...init, headers: {...init?.headers, Authorization: `Bearer ${token}`}})
    void loadManagedConversations(request, {category, query, cursor: cursors[cursors.length - 1]}, controller.signal).then(result => {
      if (current()) setData(result)
    }).catch(failure => {if (current()) setError(failure instanceof Error ? failure : 'error.loadFailed')})
      .finally(() => {if (current()) setLoading(false)})
    return () => controller.abort()
  }, [pageKey])
  const busy = loading || !!actionId
  const changeCategory = (value: Category) => {setCategory(value); setCursors(['']); setNotice(null)}
  const applySearch = () => {setQuery(search.trim()); setCursors(['']); setNotice(null); setReload(v => v + 1)}
  const change = async (row: ManagedConversation, remove: boolean) => {
    if (actionPending.current || !currentIdentity(identity)) return
    actionPending.current = true; setActionId(row.id); setNotice(null); setError('')
    const source = identity, account = getAccount(), token = getToken()
    const request: Request = (url, init) => jfetch(url, {...init, headers: {...init?.headers, Authorization: `Bearer ${token}`}})
    try {
      if (remove && !await confirm({
        title: () => text('history.deleteTitle'),
        object: row.name,
        message: () => text('history.confirmDeleteRetained', {name: '\u2068' + row.name + '\u2069'}),
        danger: true,
        okText: () => text('history.delete'),
      })) return
      if (!currentIdentity(source)) return
      if (remove) {
        const released = await permanentlyDeleteConversation(request, row.id)
        if (!currentIdentity(source)) return
        writeConversationDraftSnapshot(account, row.id, null, '', [])
        setNotice({released})
      } else {
        await restoreManagedConversation(request, row.id)
        if (!currentIdentity(source)) return
        setNotice({restored: true})
      }
      setCursors(['']); setReload(value => value + 1)
    } catch (failure) {
      if (currentIdentity(source)) setError(failure instanceof Error ? failure : 'history.error.action')
    } finally {
      actionPending.current = false
      if (mounted.current) setActionId('')
    }
  }
  const errorText = error instanceof ManagementError ? text(error.key) : error instanceof Error ? error.message : error ? text(error) : ''
  return <section className="conversation-management" aria-label={text('history.aria')}>
    <div className="cm-summary">
      <h3>{text('history.title')}</h3>
      {data && <p><strong><bdi>{displayBytes(data.summary.size_bytes)}</bdi></strong><span>{text('history.summary', {count: formatNumber(data.summary.count)})}</span></p>}
    </div>
    <details className="cm-usage-help"><summary>{text('history.capacityHelpTitle')}</summary><p>{text('history.capacityHelp')}</p></details>
    <div className="cm-toolbar">
      <nav aria-label={text('history.range')}>
        {(['all', 'recent', 'archived'] as const).map(value => (
          <button type="button" key={value} className={category === value ? 'active' : ''} aria-pressed={category === value} disabled={busy} onClick={() => changeCategory(value)}>{text(categoryKeys[value])}</button>
        ))}
      </nav>
      <form onSubmit={event => {event.preventDefault(); applySearch()}}>
        <input type="search" dir="auto" className="cfg-input" maxLength={200} placeholder={text('history.searchName')} aria-label={text('history.searchName')} value={search} disabled={busy} onChange={event => setSearch(event.target.value)}/>
        <button type="submit" className="btn sm" disabled={busy}>{text('history.search')}</button>
        <button type="button" className="btn sm" disabled={busy} onClick={() => setReload(value => value + 1)}>{text('history.refresh')}</button>
      </form>
    </div>
    {notice && <p role="status" className="cm-notice">{'released' in notice ? text('history.deleted', {size: '\u2068' + displayBytes(notice.released) + '\u2069'}) : text('history.restored')}</p>}
    {errorText && <p role="alert" className="cm-error" dir="auto">{errorText}</p>}
    {loading && <p role="status" className="muted">{text('page.loading')}</p>}
    {data && <>
      <div className="cm-column-head" aria-hidden="true">
        <span>{text('history.conversationColumn')}</span><span>{text('history.statusColumn')}</span><span>{text('history.capacity')}</span>
        <span>{text('history.lastUsedColumn')}</span><span>{text('history.actionsColumn')}</span>
      </div>
      <ul className="cm-list">
        {data.items.map(row => <li key={row.id} className="cm-row">
          <div className="cm-name"><strong title={row.name}><bdi>{row.name || text('history.unnamed')}</bdi></strong><small>{text('history.messages', {count: formatNumber(row.message_count)})}</small></div>
          <span className="cm-status">{text(row.turn_busy ? 'row.running' : row.archived ? 'category.archived' : 'history.notArchived')}</span>
          <span className="cm-size"><bdi>{displayBytes(row.size_bytes)}</bdi></span>
          <time className="cm-time" dateTime={row.updated_at}><bdi>{lastUsed(row.updated_at, noValue)}</bdi></time>
          <div className="cm-actions">
            {row.archived && <button type="button" className="btn sm" disabled={busy || row.turn_busy} onClick={() => void change(row, false)}>{text('history.restore')}</button>}
            <button type="button" className="btn sm danger" disabled={busy || row.turn_busy} title={row.turn_busy ? text('history.busyDelete') : undefined} onClick={() => void change(row, true)}>
              {text(actionId === row.id ? 'history.processing' : 'history.delete')}
            </button>
          </div>
        </li>)}
      </ul>
      {!data.items.length && <p className="cm-empty">{text(query ? 'page.empty' : category === 'archived' ? 'history.emptyArchived' : 'history.empty')}</p>}
      <div className="cm-pagination">
        <span>{text('history.pageInfo', {count: formatNumber(data.filtered_count), page: formatNumber(cursors.length)})}</span>
        <button type="button" className="btn sm" disabled={busy || cursors.length < 2} onClick={() => setCursors(rows => rows.slice(0, -1))}>{text('page.previous')}</button>
        <button type="button" className="btn sm" disabled={busy || !data.has_more || !data.next_cursor} onClick={() => setCursors(rows => [...rows, data.next_cursor!])}>{text('page.next')}</button>
      </div>
    </>}
  </section>
}
