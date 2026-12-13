import { useEffect, useRef, useState } from 'react'
import { EmptyState, ErrorBanner } from '../../../packages/dsh-ui/react'
import { hasPermission } from './auth'
import { LANGUAGE_NAMES } from './localization/common.mjs'
import { SUPPORTED_LOCALES, type Locale } from './localization/index.mjs'
import { useAdminMessages } from './localization/useAdminMessages'
import { localizationIdentity } from './localization/usePluginTextResources'

type CoverageStatus = 'complete' | 'missing' | 'not_declared' | 'unavailable'
type CoverageRow = {
  owner: string
  namespace: string | null
  status: CoverageStatus
  resource_version: string | null
  base_key_count: number | null
  missing_count: number | null
  source: 'fixed' | null
}
type CoveragePage = ({ rows: CoverageRow[] } | { keys: string[] }) & { nextCursor: string | null }
type Readback = CoveragePage | { failure: 'stale' | 'failed' }
type Cursors = (string | null)[]
type Detail = { owner: string; cursors: Cursors }

const statusKeys: Record<CoverageStatus, string> = {
  complete: 'coverage.status.complete', missing: 'coverage.status.missing',
  not_declared: 'coverage.status.notDeclared', unavailable: 'coverage.status.unavailable',
}
const PAGE_LIMIT = '10'
const isObject = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value)
const nullableString = (value: unknown): value is string | null => value === null || typeof value === 'string'
const nullableCount = (value: unknown): value is number | null => value === null || (typeof value === 'number' && Number.isSafeInteger(value) && value >= 0)

function isCoverageRow(value: unknown): value is CoverageRow {
  return isObject(value) && typeof value.owner === 'string' && !!value.owner
    && typeof value.status === 'string' && Object.prototype.hasOwnProperty.call(statusKeys, value.status)
    && nullableString(value.namespace) && nullableString(value.resource_version)
    && nullableCount(value.base_key_count) && nullableCount(value.missing_count)
    && (value.source === 'fixed' || value.source === null)
}

function readPage(value: unknown, locale: Locale, owner: string | null): CoveragePage {
  if (isObject(value) && value.locale === locale && nullableString(value.next_cursor)
    && Array.isArray(value.items) && value.items.length <= Number(PAGE_LIMIT)) {
    if (!owner && value.items.every(isCoverageRow)) return { rows: value.items, nextCursor: value.next_cursor }
    if (owner && value.owner === owner && value.items.every((key): key is string => typeof key === 'string' && !!key)) {
      return { keys: value.items, nextCursor: value.next_cursor }
    }
  }
  throw new Error('invalid_coverage_response')
}

export function LocalizationCoverage({ identity, tabId, panelId, request }: {
  identity: string
  tabId: string
  panelId: string
  request: (url: string, init?: RequestInit) => Promise<unknown>
}) {
  const { t, number } = useAdminMessages()
  const [locale, setLocale] = useState<Locale>('en')
  const [listCursors, setListCursors] = useState<Cursors>([null])
  const [detail, setDetail] = useState<Detail | null>(null)
  const [reload, setReload] = useState(0)
  const [readback, setReadback] = useState<Readback | null>(null)
  const languageSelect = useRef<HTMLSelectElement>(null)
  const detailHeading = useRef<HTMLHeadingElement>(null)
  const owner = detail?.owner ?? null
  const cursors = detail?.cursors ?? listCursors
  const cursor = cursors[cursors.length - 1]

  useEffect(() => {
    const controller = new AbortController()
    const current = () => !controller.signal.aborted && localizationIdentity() === identity && hasPermission('platform:admin')
    if (!current()) return
    const params = new URLSearchParams({ locale, limit: PAGE_LIMIT })
    if (owner) params.set('owner', owner)
    if (cursor) params.set('cursor', cursor)
    request(`/api/v1/plugin-governance/localization/coverage?${params}`, { cache: 'no-store', signal: controller.signal })
      .then(value => { if (current()) setReadback(readPage(value, locale, owner)) })
      .catch(error => { if (current()) setReadback({ failure: error?.status === 409 ? 'stale' : 'failed' }) })
    return () => controller.abort()
  }, [identity, request, locale, owner, cursor, reload])

  useEffect(() => { if (owner) detailHeading.current?.focus() }, [owner])

  const returnToStart = (nextLocale: Locale) => {
    setReadback(null)
    setDetail(null)
    setListCursors([null])
    setLocale(nextLocale)
    setReload(value => value + 1)
  }
  const changePage = (next: Cursors) => {
    setReadback(null)
    if (detail) setDetail({ owner: detail.owner, cursors: next })
    else setListCursors(next)
  }
  const retry = () => {
    setReadback(null)
    setReload(value => value + 1)
  }
  const page = readback && 'nextCursor' in readback ? readback : null
  const failure = readback && 'failure' in readback ? readback.failure : null
  const countText = (value: number | null) => value === null ? '—' : number(value)

  return <section className="localization-coverage" role="tabpanel" id={panelId} aria-labelledby={tabId} aria-busy={readback === null}>
    <p>{t('coverage.description')}</p>
    <p>{t('coverage.databaseExcluded')}</p>
    <div className="pg-actions coverage-controls">
      <label className="coverage-language">
        {t('coverage.language')}
        <select ref={languageSelect} value={locale} className="cfg-select" onChange={event => {
          const value = event.target.value as Locale
          if (SUPPORTED_LOCALES.includes(value)) returnToStart(value)
        }}>
          {SUPPORTED_LOCALES.map(code => <option key={code} value={code} lang={code} dir={code === 'ar' ? 'rtl' : 'ltr'}>{LANGUAGE_NAMES[code]}</option>)}
        </select>
      </label>
      {detail && <button type="button" className="btn sm" onClick={() => {
        languageSelect.current?.focus()
        setReadback(null)
        setDetail(null)
      }}>{t('coverage.backToList')}</button>}
    </div>
    {detail && <div>
      <h3 ref={detailHeading} tabIndex={-1}>{t('coverage.detailTitle')}</h3>
      <p><bdi dir="ltr">{detail.owner}</bdi></p>
    </div>}
    {!readback && <p role="status">{t('common.loading')}</p>}
    {failure && <ErrorBanner>
      <p>{t(failure === 'stale' ? 'coverage.snapshotChanged' : 'coverage.loadFailed')}</p>
      <button type="button" className="btn sm" onClick={failure === 'stale' ? () => returnToStart(locale) : retry}>
        {t(failure === 'stale' ? 'common.reload' : 'common.retry')}
      </button>
    </ErrorBanner>}
    {page && 'rows' in page && (
      page.rows.length === 0 ? <EmptyState>{t('coverage.empty')}</EmptyState> :
      <div className="account-table-wrap" role="region" tabIndex={0} aria-label={t('plugin.governance.tab.coverage')}>
        <table className="account-table">
          <thead><tr>
            <th scope="col">{t('coverage.owner')}</th>
            <th scope="col">{t('table.status')}</th>
            <th scope="col">{t('coverage.namespace')}</th>
            <th scope="col">{t('coverage.version')}</th>
            <th scope="col">{t('coverage.baseCount')}</th>
            <th scope="col">{t('coverage.missingCount')}</th>
            <th scope="col">{t('coverage.source')}</th>
          </tr></thead>
          <tbody>{page.rows.map(row => <tr key={row.owner}>
            <td><bdi dir="ltr">{row.owner}</bdi>
              {row.status === 'missing' && row.missing_count !== null && row.missing_count > 0 &&
                <button type="button" className="pg-link coverage-detail-link" onClick={() => {
                  setReadback(null); setDetail({ owner: row.owner, cursors: [null] })
                }}>{t('coverage.showMissing')}</button>}
            </td>
            <td>{t(statusKeys[row.status])}</td>
            <td><bdi dir="ltr">{row.namespace ?? '—'}</bdi></td>
            <td><bdi dir="ltr">{row.resource_version ?? '—'}</bdi></td>
            <td>{countText(row.base_key_count)}</td>
            <td>{countText(row.missing_count)}</td>
            <td>{row.source === 'fixed' ? t('coverage.source.fixed') : '—'}</td>
          </tr>)}</tbody>
        </table>
      </div>
    )}
    {page && 'keys' in page && (
      page.keys.length === 0 ? <EmptyState>{t('coverage.emptyKeys')}</EmptyState> :
      <ul className="coverage-keys">{page.keys.map(key => <li key={key}><bdi dir="ltr"><code>{key}</code></bdi></li>)}</ul>
    )}
    {page && <div className="pg-actions coverage-controls">
      <button type="button" className="btn sm" disabled={cursors.length === 1} onClick={() => changePage(cursors.slice(0, -1))}>{t('pagination.previous')}</button>
      <button type="button" className="btn sm" disabled={!page.nextCursor} onClick={() => changePage([...cursors, page.nextCursor])}>{t('pagination.next')}</button>
    </div>}
  </section>
}
