import {usePluginDisplay} from './plugin-display'
import { PageHeading } from '../../../packages/dsh-ui/react'
import { useUiNumberFormatter } from '../../../packages/dsh-ui/localization.tsx'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { getAccount, getToken } from './auth'
import { useAssetMessages } from './localization/useAssetMessages'
import { AssetCard, AssetEmpty, AssetToolbar, BackButton, useAssetLayout } from './asset-ui'
import { hasToolPage, isFrontAsset, matchesAsset, preferenceKey, restoreSelection } from './asset-ui-model'

export interface CenterEntry {
  id: string; sourceId: string; name: string; description: string; category?: string; icon?: string
  kind: 'capability' | 'resource' | 'tool'; version?: string; upgraded?: boolean; pending?: boolean; frontKey?: string
  mount?: string // 'none' | 'chat' | 'task' | 'both'
}
const kinds = [['all', 'center.all'], ['capability', 'center.capabilities'], ['tool', 'center.tools'], ['resource', 'center.resources']] as const
async function responseError(response: Response, fallback: string) {
  const data = await response.json().catch(() => null)
  return new Error(typeof data?.detail === 'string' ? data.detail : `${fallback}（${response.status}）`)
}

/** Favorites only affect presentation. The host remains the source of permissions. */
export function CapabilityCenterHome({ entries: allEntries, loading, onOpen, onDefine, onRetry, tabs }: { entries: CenterEntry[]; loading: boolean; onOpen: (entry: CenterEntry) => void; onDefine: () => void; onRetry: () => void; tabs?: ReactNode }) {
  const display=usePluginDisplay()
  const { t } = useAssetMessages()
  const number = useUiNumberFormatter()
  const entries = allEntries.filter(isFrontAsset).filter(e=>display.visible(e.sourceId,'sidebar')&&display.visible(e.sourceId,'front'))
  const [owner] = useState(() => {
    const account = getAccount()
    return { tenant: account?.tenant_id || '', account: account?.id || '', token: getToken() }
  })
  const key = preferenceKey(owner.tenant, owner.account, 'picked-v1')
  const [raw, setRaw] = useState<string | null>(() => { try { return localStorage.getItem(key) } catch { return null } })
  const selected = new Set(restoreSelection(raw, allEntries.filter(isFrontAsset).map(e => e.id)))
  const [catalog, setCatalog] = useState(false)
  const [query, setQuery] = useState('')
  const [catalogQuery, setCatalogQuery] = useState('')
  const [kind, setKind] = useState('all')
  const [catalogKind, setCatalogKind] = useState('all')
  const [category, setCategory] = useState('')
  const [layout, setLayout] = useAssetLayout('center')
  const [workbench, setWorkbench] = useState<Set<string>>(new Set())
  const [workbenchPages, setWorkbenchPages] = useState<Set<string>>(new Set())
  const entryHasPage = (entry: CenterEntry) => hasToolPage(entry.frontKey, workbenchPages.has(entry.sourceId))
  const [wbReady, setWbReady] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const saving = useRef(false)
  const workbenchRequest = useRef(0)
  const workbenchRevision = useRef<string | number | null>(null)
  const invokeWorkbench=async(payload:Record<string,unknown>)=>{
    if(!checkOwner())throw Error('登录账号已变化');const response=await fetch('/api/v1/hosted-plugins/workbench/invoke',{method:'POST',headers:{Authorization:`Bearer ${owner.token}`,'Content-Type':'application/json'},body:JSON.stringify(payload)});
    if(!checkOwner())throw Error('登录账号已变化');if(!response.ok)throw await responseError(response,'工作台请求失败');const body=await response.json();if(!checkOwner())throw Error('登录账号已变化');if(body?.ok!==true||!body.result)throw Error(body?.error||'工作台回执缺失');return body.result
  }
  const mountsRequest = useRef(0)
  const mounted = useRef(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  // 分组折叠 + 卡片拖拽排序（能力中心首页，分组名不可修改）
  const [collapsedGroups, setCollapsedGroups] = useState<Set<string>>(new Set())
  const [dragId, setDragId] = useState<string | null>(null)
  const [overId, setOverId] = useState<string | null>(null)
  const orderKey = preferenceKey(owner.tenant, owner.account, 'picked-order-v1')
  const [order, setOrder] = useState<string[]>(() => { try { return JSON.parse(localStorage.getItem(orderKey) || '[]') } catch { return [] } })
  const persistOrder = (next: string[]) => { setOrder(next); try { localStorage.setItem(orderKey, JSON.stringify(next)) } catch {} }
  const checkOwner = () => {
    if (!mounted.current) return false
    const current = getAccount()
    if ((current?.tenant_id || '') === owner.tenant && (current?.id || '') === owner.account && getToken() === owner.token) return true
    setError('登录账号已变化，请重新进入能力中心。'); setNotice(''); setWbReady(false)
    return false
  }
  const loadWorkbench = async () => {
    if (!checkOwner()) return
    const request = ++workbenchRequest.current
    const current = () => checkOwner() && request === workbenchRequest.current
    setWbReady(false); setWorkbenchPages(new Set())
    try {
      const state=await invokeWorkbench({action:'state'})
      if(!current())return
      const data=Array.isArray(state.document?.tools)?state.document.tools.map((row:any)=>({id:row.tool_id})):null
      const catalog=state.catalog
      if(!Array.isArray(data)||!Array.isArray(catalog)||state.revision===undefined||state.revision===null)throw Error('工作台返回的数据无法读取，请重试。')
      workbenchRevision.current=state.revision
      setWorkbenchPages(new Set(catalog.filter(row => row.front_available === true).map(row => row.id)))
      setWorkbench(new Set(data.map(x => x.id))); setWbReady(true); setError('')
    } catch (e) { if (current()) setError(e instanceof Error ? e.message : String(e)) }
  }
  useEffect(() => { mounted.current = true; loadWorkbench(); return () => { mounted.current = false } }, [])
  useEffect(() => {
    const refreshSelection = () => { if (checkOwner()) { try { setRaw(localStorage.getItem(key)) } catch { setError('浏览器未能读取选择，请重试。') } } }
    window.addEventListener('dsh:asset-selection-changed', refreshSelection)
    return () => window.removeEventListener('dsh:asset-selection-changed', refreshSelection)
  }, [])
  const pick = (entry: CenterEntry, add: boolean) => {
    if (!checkOwner()) return
    const next = new Set(selected)
    if (add) next.add(entry.id); else next.delete(entry.id)
    const value = JSON.stringify([...next])
    try { localStorage.setItem(key, value); setRaw(value); window.dispatchEvent(new Event('dsh:asset-selection-changed')); setError(''); setNotice(`${entry.name}已${add ? '添加到' : '移出'}我的能力`) } catch { setError('浏览器未能保存选择，请检查存储设置后重试。') }
  }
  const toggleWorkbench = async (entry: CenterEntry) => {
    if (!checkOwner()) return
    if (!wbReady || saving.current || entry.kind !== 'tool' || !entryHasPage(entry) || !display.visible(entry.sourceId,'workbench')) return
    saving.current = true; setBusy(entry.id); setError(''); setNotice('')
    const added = workbench.has(entry.sourceId)
    try {
      await invokeWorkbench({action:added?'remove':'add',tool_id:entry.sourceId,revision:workbenchRevision.current})
      const state=await invokeWorkbench({action:'state'})
      if(!checkOwner())return
      const rows=state.document?.tools
      if(!Array.isArray(rows)||rows.some((row:any)=>row.tool_id===entry.sourceId)===added)throw Error('保存后选择未确认，请重新读取。')
      workbenchRevision.current=state.revision
      setWorkbench(new Set(rows.map((row:any)=>row.tool_id)))
      setNotice(`${entry.name}已${added ? '移出' : '加入'}工作台`)
      window.dispatchEvent(new Event('dsh:workbench-changed'))
    } catch (e) { if (checkOwner()) {const reason=e instanceof Error?e.message:String(e);setWbReady(false);await loadWorkbench();if(checkOwner())setError(reason)} } finally { saving.current = false; if (mounted.current) setBusy(null) }
  }
  const scope = entries.filter(e => catalog || selected.has(e.id))
  const activeKind = catalog ? catalogKind : kind
  const categories = [...new Set(scope.map(e => e.category || '未分类'))]
  // A literal custom category can share the fallback group; preserve that name.
  const hasNamedUncategorized = scope.some(e => e.category === '未分类')
  const categoryLabel = (value: string) => value === '未分类' && !hasNamedUncategorized ? t('center.uncategorized') : value
  const items = scope.filter(e => {
    const kindMatch = activeKind === 'all' ? true
      : activeKind === 'mount-chat' ? e.kind === 'capability' && (e.mount === 'chat' || e.mount === 'both')
      : activeKind === 'mount-task' ? e.kind === 'capability' && (e.mount === 'task' || e.mount === 'both')
      : activeKind === 'workbench' ? workbench.has(e.sourceId)
      : e.kind === activeKind
    return kindMatch && (catalog || !category || (e.category || '未分类') === category) && matchesAsset(e, catalog ? catalogQuery : query)
  })
  // 按分类分组（分组名不可修改），卡片按本地拖拽顺序排序
  const sortedItems = [...items].sort((a, b) => {
    const ia = order.indexOf(a.id), ib = order.indexOf(b.id)
    if (ia === -1 && ib === -1) return 0
    if (ia === -1) return 1
    if (ib === -1) return -1
    return ia - ib
  })
  const grouped = () => {
    const map = new Map<string, CenterEntry[]>()
    for (const e of sortedItems) {
      const c = e.category || '未分类'
      if (!map.has(c)) map.set(c, [])
      map.get(c)!.push(e)
    }
    return [...map.entries()]
  }
  const toggleGroup = (cat: string) => setCollapsedGroups(prev => { const n = new Set(prev); if (n.has(cat)) n.delete(cat); else n.add(cat); return n })
  const moveCard = (targetId: string, pos: 'before' | 'after') => {
    if (!dragId || dragId === targetId) return
    const src = items.find(e => e.id === dragId), tgt = items.find(e => e.id === targetId)
    if (!src || !tgt || (src.category || '未分类') !== (tgt.category || '未分类')) return
    const base = order.length ? order : items.map(e => e.id)
    const next = base.filter(id => items.some(e => e.id === id))
    let from = next.indexOf(dragId)
    if (from === -1) { next.push(dragId); from = next.length - 1 }
    const [moved] = next.splice(from, 1)
    const to = next.indexOf(targetId)
    next.splice(pos === 'after' ? to + 1 : to, 0, moved)
    persistOrder(next)
    setDragId(null); setOverId(null)
  }
  const openWorkbench = () => window.dispatchEvent(new CustomEvent('dsh:open-board'))
  const errors = <>{error && <div className="asset-notice asset-error" role="alert">{error}{!wbReady && <button className="btn sm" onClick={loadWorkbench}>{t('center.retryWorkbench')}</button>}</div>}{notice && <div className="asset-notice" role="status">{notice}</div>}</>
  const wbAction = (entry: CenterEntry) => entry.kind === 'tool' && entryHasPage(entry) && <button className="btn sm" disabled={busy !== null || !wbReady || !display.visible(entry.sourceId,'workbench')} aria-pressed={workbench.has(entry.sourceId)} onClick={() => toggleWorkbench(entry)}>{t(busy === entry.id ? 'center.workbench.saving' : workbench.has(entry.sourceId) ? 'center.workbench.added' : 'center.workbench.add')}</button>
  // U28-11: 账号级挂载使用 /me/asset-mounts（per-account，不影响全局）
  // 全局 mount 字段（entry.mount）决定资格；账号级 mounted 集合决定个人选择
  // Ben 2026-10-02：个人挂载同时控制快捷列表和AI直接调用，服务端复验授权及启用。
  const [myMounts, setMyMounts] = useState<Set<string>>(new Set())
  const [mountsReady, setMountsReady] = useState(false)
  const [mountsError, setMountsError] = useState('')
  useEffect(() => { retryMounts() }, [])
  const retryMounts = () => {
    if (!checkOwner()) return
    const request = ++mountsRequest.current
    const current = () => checkOwner() && request === mountsRequest.current
    setMountsError(''); setMountsReady(false)
    fetch('/api/v1/me/asset-mounts', { headers: { Authorization: `Bearer ${owner.token}` } })
      .then(r => r.ok ? r.json() : Promise.reject(new Error(`加载失败 ${r.status}`)))
      .then(d => { if (!current()) return; if (!Array.isArray(d?.mounted)) throw new Error('个人挂载响应异常'); { setMyMounts(new Set(d.mounted.map((m: any) => `${m.asset_type}:${m.asset_id}`))); setMountsReady(true) } })
      .catch(e => { if (current()) setMountsError(e instanceof Error ? e.message : '重试失败') })
  }
  useEffect(() => {
    const refreshWorkbench = (event: Event) => { if (event instanceof CustomEvent && event.detail?.source === 'usage') setNotice(''); void loadWorkbench() }
    const refreshMounts = (event: Event) => { if (event instanceof CustomEvent && event.detail?.source === 'usage') setNotice(''); retryMounts() }
    const refreshStorage = (event: StorageEvent) => { if (event.key === key && checkOwner()) { try { setRaw(localStorage.getItem(key)) } catch { setError('浏览器未能读取选择，请重试。') } } }
    window.addEventListener('dsh:workbench-changed', refreshWorkbench)
    window.addEventListener('conversation-shortcuts-changed', refreshMounts)
    window.addEventListener('storage', refreshStorage)
    return () => { window.removeEventListener('dsh:workbench-changed', refreshWorkbench); window.removeEventListener('conversation-shortcuts-changed', refreshMounts); window.removeEventListener('storage', refreshStorage) }
  }, [])
  const toggleAccountMount = async (entry: CenterEntry) => {
    if (!['capability', 'resource'].includes(entry.kind) || busy || !mountsReady) return
    if (!checkOwner()) return
    const key = `${entry.kind}:${entry.sourceId}`
    const isMounted = myMounts.has(key)
    setBusy(entry.id); setError(''); setNotice('')
    try {
      const url = '/api/v1/me/asset-mounts'
      const opts: RequestInit = isMounted
        ? { method: 'DELETE', headers: { Authorization: `Bearer ${owner.token}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ asset_type: entry.kind, asset_id: entry.sourceId }) }
        : { method: 'POST', headers: { Authorization: `Bearer ${owner.token}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ asset_type: entry.kind, asset_id: entry.sourceId }) }
      const res = await fetch(url, opts)
      if (!checkOwner()) return
      if (!res.ok) throw await responseError(res, '挂载设置保存失败')
      setMyMounts(prev => { const next = new Set(prev); if (isMounted) next.delete(key); else next.add(key); return next })
      setNotice(`${entry.name} 已${isMounted ? '从会话移除' : '挂载到会话'}`)
      window.dispatchEvent(new Event('conversation-shortcuts-changed'))
    } catch (e) { if (checkOwner()) setError(e instanceof Error ? e.message : String(e)) } finally { if (mounted.current) setBusy(null) }
  }
  const mountCheckboxes = (entry: CenterEntry) => {
    if (!['capability', 'resource'].includes(entry.kind)) return null
    const cur = entry.mount || 'none'
    const hasChat = cur === 'chat' || cur === 'both'
    const hasTask = cur === 'task' || cur === 'both'
    const qualified = hasChat || hasTask
    const myKey = `${entry.kind}:${entry.sourceId}`
    const myMounted = myMounts.has(myKey)
    if (!qualified) return <div className="quick-mount"><small className="muted">{t('center.mount.none')}</small></div>
    return <div className="quick-mount">
      <label title={t(hasChat ? 'center.mount.chatGranted' : 'center.mount.chatDenied')}><input type="checkbox" checked={hasChat} disabled readOnly /> {t('center.mountChat')}</label>
      <label title={t(hasTask ? 'center.mount.taskGranted' : 'center.mount.taskDenied')}><input type="checkbox" checked={hasTask} disabled readOnly /> {t('center.mountTask')}</label>
      <label title={!mountsReady && mountsError ? `加载失败：${mountsError}` : t('center.mount.personalHint')}><input type="checkbox" checked={myMounted} onChange={() => toggleAccountMount(entry)} disabled={busy !== null || !mountsReady || (!hasChat && !myMounted)} /> {t('center.mount.personal')}</label>
      {!mountsReady && mountsError && <button className="btn sm" onClick={retryMounts} style={{ fontSize: 12, padding: '2px 6px' }}>{t('center.retry')}</button>}
    </div>
  }
  return <div className="asset-page-inner">
    {catalog && <BackButton label={t('center.back')} onClick={() => { setCatalog(false); setNotice('') }} />}
    <PageHeading className="asset-heading"><div><h2>{t(catalog ? 'center.addTitle' : 'center.title')}</h2><p>{t(catalog ? 'center.addDescription' : 'center.description')}</p></div>{catalog ? <button className="btn sm" onClick={onDefine}>{t('center.define')}</button> : <button className="btn sm" onClick={openWorkbench}>{t('center.openWorkbench')}</button>}</PageHeading>
    {tabs}
    <div className="asset-summary">
      <span><strong>{loading || !display.ready ? '—' : number(entries.filter(e => selected.has(e.id)).length)}</strong> {t('center.summary.mine')}</span>
      <span><strong>{loading || !display.ready ? '—' : number(entries.filter(e => !selected.has(e.id)).length)}</strong> {t('center.summary.addable')}</span>
    </div>
    <AssetToolbar query={catalog ? catalogQuery : query} onQuery={catalog ? setCatalogQuery : setQuery} layout={layout} onLayout={setLayout}/>
    <div className="asset-filters" aria-label={t('center.type')}>{kinds.map(([value, label]) => <button key={value} aria-pressed={activeKind === value} onClick={() => catalog ? setCatalogKind(value) : setKind(value)}>{t(label)} <small>{number(value === 'all' ? scope.length : scope.filter(e => e.kind === value).length)}</small></button>)}{!catalog && <>
      <button aria-pressed={kind === 'mount-chat'} onClick={() => setKind(kind === 'mount-chat' ? 'all' : 'mount-chat')}>{t('center.mountChat')} <small>{number(scope.filter(e => e.kind === 'capability' && (e.mount === 'chat' || e.mount === 'both')).length)}</small></button>
      <button aria-pressed={kind === 'mount-task'} onClick={() => setKind(kind === 'mount-task' ? 'all' : 'mount-task')}>{t('center.mountTask')} <small>{number(scope.filter(e => e.kind === 'capability' && (e.mount === 'task' || e.mount === 'both')).length)}</small></button>
      <button aria-pressed={kind === 'workbench'} onClick={() => setKind(kind === 'workbench' ? 'all' : 'workbench')}>{t('center.inWorkbench')} <small>{number(scope.filter(e => workbench.has(e.sourceId)).length)}</small></button>
    </>} {!catalog && <select aria-label={t('center.category')} value={category} onChange={e => setCategory(e.target.value)}><option value="">{t('center.allCategories')}</option>{categories.map(c => <option key={c} value={c}>{categoryLabel(c)}</option>)}</select>}</div>
    {errors}{display.error&&<div role="alert" className="asset-notice asset-error">{display.error} <button className="btn sm" onClick={()=>window.dispatchEvent(new Event('dsh:plugin-display-changed'))}>{t('center.retry')}</button></div>}
    {loading||!display.ready ? <AssetEmpty>{t('status.loading')}</AssetEmpty> : <>
      <div className="asset-result-count">{t(catalog ? 'center.results.catalog' : 'center.results.mine', { count: number(items.length) })}</div>
      {grouped().map(([cat, list]) => {
        const collapsed = collapsedGroups.has(cat)
        return <div key={cat}>
          <button className="asset-group-toggle" aria-expanded={!collapsed} onClick={() => toggleGroup(cat)}><span className="asset-caret">{collapsed ? '▸' : '▾'}</span><bdi>{categoryLabel(cat)}</bdi><small>{number(list.length)}</small></button>
          {!collapsed && <div className={`asset-grid${layout === 'list' ? ' is-list' : ''}`}>
            {list.map(entry => (
              <div key={entry.id} className={`asset-governance-card${dragId === entry.id ? ' dragging' : ''}${overId === entry.id && dragId !== entry.id ? ' drag-over' : ''}`}
                onDragOver={e => { e.preventDefault(); setOverId(entry.id) }}
                onDrop={e => { e.preventDefault(); const rect = e.currentTarget.getBoundingClientRect(); moveCard(entry.id, e.clientY < rect.top + rect.height / 2 ? 'before' : 'after') }}>
                <span className="drag-grip" draggable title={t('center.reorder')} onDragStart={e => { setDragId(entry.id); e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', entry.id) }} onDragEnd={() => { setDragId(null); setOverId(null) }}>⠿</span>
                <AssetCard name={entry.name} description={entry.description} icon={entry.icon} onOpen={() => onOpen(entry)} meta={<>
                  {entry.upgraded && <span className="notify-dot" title={t('center.upgraded')}/>}{entry.version && <span><bdi>{entry.version}</bdi></span>}{entry.pending && <span className="badge pending">{t('status.pendingPublication')}</span>}<span><bdi>{entry.category || t('center.uncategorized')}</bdi></span>
                </>} actions={<div className="asset-card-actions" style={{ display: 'flex', flexDirection: 'column', gap: 8, width: '100%' }}>
                  {catalog ? <button className={`btn sm ${selected.has(entry.id) ? '' : 'primary'}`} disabled={selected.has(entry.id)} onClick={() => pick(entry, true)}>{selected.has(entry.id) ? t('center.added') : <><span aria-hidden="true">＋</span> {t('center.add')}</>}</button> : <>
                    {mountCheckboxes(entry)}
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>{wbAction(entry)}<button className="btn sm" onClick={() => onOpen(entry)}>{t('center.open')}</button></div>
                  </>}
                </div>}/>
              </div>
            ))}
          </div>}
        </div>
      })}
      {items.length === 0 && <AssetEmpty>{t((catalog ? catalogQuery : query) || activeKind !== 'all' || category ? 'center.empty.match' : catalog ? 'center.empty.catalog' : 'center.empty.home')}{catalog && <div><button className="btn sm" onClick={onRetry}>{t('center.refresh')}</button></div>}</AssetEmpty>}
      {!catalog && <button className="asset-add" style={{ width: '100%' }} onClick={() => { setCatalogQuery(''); setCatalogKind('all'); setCatalog(true); setNotice('') }}><b aria-hidden="true">＋</b><span>{t('center.addTitle')}</span></button>}
    </>}
  </div>
}
