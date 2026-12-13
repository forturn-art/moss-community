import {useOutputMessages} from './localization/useOutputMessages'
import { CopyablePre } from './copyable-pre'
import { FileChip } from './document-workspace'
import { useState, type ReactNode } from 'react'
import ReactMarkdown from 'react-markdown'
import { markdownTableComponents } from './markdown-table'
import gfm from 'remark-gfm'
import { getToken } from './auth'

const API = '/api/v1'
// 文件预览/下载走 window.open 无法带 Authorization 头 → 拼 ?token= 兜底
export function fileUrl(path: string) {
  const token = getToken()
  return `${API}${path}${path.includes('?') ? '&' : '?'}token=${encodeURIComponent(token)}`
}

// 文件引用判定：仅在对象含文件扩展名（或明确 url）时视为附件；不凭 id/name/size/created_at 猜测业务对象。
const FILE_EXT = /\.(pdf|xlsx?|xls|csv|docx?|doc|pptx?|ppt|png|jpe?g|gif|webp|txt|zip|json|md|html?)$/i
function isFileRef(x: any): boolean {
  if (!x || typeof x !== 'object' || Array.isArray(x)) return false
  if (typeof x.id !== 'string' || typeof x.name !== 'string') return false
  return FILE_EXT.test(x.name) || typeof x.url === 'string'
}

function cellText(v: any): string {
  if (v === undefined || v === null) return ''
  if (typeof v === 'object') {
    if (isFileRef(v)) return v.name
    try { return JSON.stringify(v) } catch { return String(v) }
  }
  return String(v)
}

function fileChip(f: any, i: number, ui: ReturnType<typeof useOutputMessages>) {
  return <FileChip key={i} file={{id:f?.id || '',name:f?.name || ui.t('file.fallback')}}/>
}

function TableValue({ rows }: { rows: any[] }) {
  const ui = useOutputMessages()
  const [showAll, setShowAll] = useState(false)
  const matrix = rows.every(Array.isArray)
  const keys = matrix ? [] : Array.from(new Set(rows.flatMap((x) => Object.keys(x))))
  const dataRows = matrix ? rows.slice(1) : rows
  const shown = showAll ? dataRows : dataRows.slice(0, 50)
  return (
    <div style={{ maxWidth: '100%', minWidth: 0 }}>
      <div style={{ maxWidth: '100%', overflowX: 'auto' }}>
        <table className="cap-out-table">
          {matrix ? <>
            <thead><tr>{(rows[0] || []).map((cell: any, i: number) => <th key={i}>{cellText(cell)}</th>)}</tr></thead>
            <tbody>{shown.map((row: any[], i: number) => <tr key={i}>{row.map((cell, j) => <td key={j}>{cellText(cell)}</td>)}</tr>)}</tbody>
          </> : <>
            <thead><tr>{keys.map((k) => <th key={k}>{k}</th>)}</tr></thead>
            <tbody>{shown.map((row, i) => <tr key={i}>{keys.map((k) => <td key={k}>{cellText(row[k])}</td>)}</tr>)}</tbody>
          </>}
        </table>
      </div>
      {dataRows.length > 50 && <button className="btn sm" style={{ marginTop: 6 }} onClick={() => setShowAll(!showAll)}>{showAll ? ui.t('table.collapse') : ui.t('table.showAll',{count:ui.number(dataRows.length)})}</button>}
    </div>
  )
}

// 按输出定义的 type + 实际交付契约渲染值；不继续加猜测特征。
function renderValue(v: any, ui: ReturnType<typeof useOutputMessages>, fieldType?: string): any {
  if (v === undefined || v === null) return null
  // 文件交付契约：type=file 时值即文件引用（单个或数组）
  if (fieldType === 'file') {
    const refs = Array.isArray(v) ? v : [v]
    return <div className="cap-out-files">{refs.map((f, i) => fileChip(f,i,ui))}</div>
  }
  // 业务对象 / 未知结构：可读 JSON
  if (fieldType === 'object') {
    let s = ''
    try { s = JSON.stringify(v, null, 2) } catch { s = String(v) }
    return <CopyablePre className="cap-out-json">{s}</CopyablePre>
  }
  // 表格：对象数组 → 表格（全列，>50 行给展开）
  if (fieldType === 'table') {
    if (Array.isArray(v) && v.length === 0) return <div className="cap-out-val">{ui.t('value.empty')}</div>
    if (Array.isArray(v) && (v.every(Array.isArray) || v.every((x) => x && typeof x === 'object' && !Array.isArray(x)))) return <TableValue rows={v} />
    return renderValue(v,ui)
  }
  if (Array.isArray(v)) {
    if (v.length === 0) return <div className="cap-out-val">{ui.t('value.empty')}</div>
    if (v.every(Array.isArray) || v.every((x) => x && typeof x === 'object' && !Array.isArray(x))) return <TableValue rows={v} />
    // 混合/基本类型数组：逐项渲染（文件+文字都不丢）
    return (
      <div className="cap-out-list">
        {v.map((item, i) => <div key={i} className="cap-out-list-item">{renderValue(item,ui)}</div>)}
      </div>
    )
  }
  // 单文件引用（无 type 声明时靠文件扩展名）
  if (isFileRef(v)) return <div className="cap-out-files">{fileChip(v,0,ui)}</div>
  if (typeof v === 'object') {
    let s = ''
    try { s = JSON.stringify(v, null, 2) } catch { s = String(v) }
    return <CopyablePre className="cap-out-json">{s}</CopyablePre>
  }
  if (v === '') return <div className="cap-out-val">{ui.t('value.empty')}</div>
  return <div className="cap-out-val" dir="auto">{String(v)}</div>
}

export type CapabilityHistoryItem = {
  id: string
  version_no: number
  created_at: string
  details_visible: boolean
  input: Record<string, unknown>
  output: Record<string, unknown>
}

export function CapabilityRunHistory({ runs, expandedId, onExpand, emptyText }: {
  runs: CapabilityHistoryItem[]
  expandedId: string | null
  onExpand: (id: string | null) => void
  emptyText: string
}) {
  if (!runs.length) return <p className="muted">{emptyText}</p>
  return <>{runs.map(run => {
    const visible = run.details_visible === true
    const open = visible && expandedId === run.id
    const date = <time className="muted" dateTime={run.created_at}>{new Date(run.created_at).toLocaleString()} · v{run.version_no}</time>
    return <div key={run.id} style={{ borderBottom: '1px solid var(--border-soft)', padding: '6px 0' }}>
      {visible ? <button type="button" aria-expanded={open} onClick={() => onExpand(open ? null : run.id)}
        style={{ display: 'flex', alignItems: 'center', gap: 10, width: '100%', textAlign: 'start', font: 'inherit', fontSize: 13, color: 'inherit', background: 'none', border: 0, padding: 0, cursor: 'pointer' }}>
        {date}
        <span style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{String(run.input?.query || '').slice(0, 60) || '（无输入）'}</span>
        <span className="muted" style={{ flexShrink: 0 }}>{open ? '▴ 收起' : '▾ 展开'}</span>
      </button> : <div className="muted" style={{ display: 'flex', flexWrap: 'wrap', gap: 10, fontSize: 13 }}>{date}<span>仅运行人可看详情</span></div>}
      {open && <div style={{ marginTop: 6, padding: '8px 10px', background: 'var(--sidebar-bg)', borderRadius: 8 }}>
        <CapabilityOutput output={run.output} />
      </div>}
    </div>
  })}</>
}

// 能力成果通用展示：读取运行记录里保存的能力输出定义快照 + 结构化值 + 原始答案。
// 任务页与能力运行（对话侧 CapabilityDetail 运行标签）共用此组件；字段名/类型/值全部来自快照，不硬编码。
export function CapabilityOutput({ output, renderAnswer }: { output: Record<string, any>; renderAnswer?: (answer: string) => ReactNode }) {
  const ui = useOutputMessages()
  const [rawOpen, setRawOpen] = useState(false)
  const [answerOpen, setAnswerOpen] = useState(false)
  const o = output || {}
  const fields: any[] = Array.isArray(o.outputs) ? o.outputs : []
  const values: Record<string, any> = (o.values && typeof o.values === 'object') ? o.values : {}
  const answer = typeof o.answer === 'string' ? o.answer : ''
  const err = typeof o.error === 'string' ? o.error : ''
  const capName = o.capability_name || ''
  const ver = o.version_no ? ` v${o.version_no}.${o.minor_no ?? 0}` : ''
  const valOf = (f: any): any => {
    const k = f.key || f.name
    if (k && Object.prototype.hasOwnProperty.call(values, k)) return values[k]
    if (f.name && Object.prototype.hasOwnProperty.call(values, f.name)) return values[f.name]
    return undefined
  }
  return (
    <div className="cap-output" style={{ minWidth: 0, maxWidth: '100%' }}>
      <div className="cap-out-head">{capName ? ui.t('output.namedTitle',{name:ui.bidi(capName),version:ver ? ' '+ui.bidi(ver.trim()) : ''}) : ui.t('output.title')}</div>
      {err && <div className="cap-out-err">{ui.t('output.failed',{error:ui.bidi(err)})}</div>}
      {!answer && !err && !fields.length && !Object.keys(values).length && !['table', 'rows', 'detail', 'attachment'].some(key => o[key] != null) && <div className="muted">{ui.t('output.empty')}</div>}
      {fields.length > 0 ? <div className="cap-out-fields">
        {fields.map((f, i) => {
          const value = valOf(f)
          return <div key={f.key || f.name || i} className="cap-out-field">
            <div className="cap-out-label"><span className="cap-out-name"><bdi>{f.name}</bdi></span>{f.desc && <span className="cap-out-desc"><bdi>{f.desc}</bdi></span>}{f.type && <span className="cap-out-type">{ui.type(f.type)}</span>}{f.optional && <span className="cap-out-opt">{ui.t('output.optional')}</span>}</div>
            {value === undefined || value === null ? <div className="cap-out-val missing">{ui.t(f.optional ? 'output.notProvided' : 'output.missingRequired')}</div> : renderValue(value,ui,f.type)}
          </div>
        })}
      </div> : Object.keys(values).length > 0 ? renderValue(values,ui) : null}
      {Object.prototype.hasOwnProperty.call(o, 'table') && <section aria-label={ui.t('output.table.aria')}><div className="cap-out-label">{ui.t('output.table.title')}</div>{renderValue(o.table,ui,'table')}</section>}
      {['rows', 'detail'].filter(key => Object.prototype.hasOwnProperty.call(o, key)).map(key => <section key={key} aria-label={ui.t(key==='rows' ? 'output.rows' : 'output.detail')}><div className="cap-out-label">{ui.t(key==='rows' ? 'output.rows' : 'output.detail')}</div>{renderValue(o[key],ui)}</section>)}
      {answer && <>
        <div className="cap-out-answer">{renderAnswer ? renderAnswer(answer) : <ReactMarkdown components={markdownTableComponents} remarkPlugins={[gfm]}>{answer}</ReactMarkdown>}</div>
        <details className="cap-out-answer" onToggle={e => setAnswerOpen(e.currentTarget.open)}><summary>{ui.t('output.originalAnswer')}</summary>{answerOpen && <CopyablePre data-original-answer style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{answer}</CopyablePre>}</details>
      </>}
      {o.attachment && <div className="cap-out-files" style={{ marginTop: 10 }}><a className="file-chip" href={fileUrl(o.attachment.url)} target="_blank" rel="noreferrer" title={ui.t('output.download',{name:ui.bidi(o.attachment.name)})}>📥 {ui.t(o.attachment.rows ? 'output.downloadRows' : 'output.download',{name:ui.bidi(o.attachment.name),...(o.attachment.rows ? {count:typeof o.attachment.rows==='number' ? ui.number(o.attachment.rows) : String(o.attachment.rows)} : {})})}</a></div>}
      <details className="cap-out-answer" onToggle={e => setRawOpen(e.currentTarget.open)}><summary>{ui.t('output.rawReceipt')}</summary>{rawOpen && <CopyablePre className="cap-out-json" style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxWidth: '100%', overflow: 'auto' }}>{JSON.stringify(o, null, 2)}</CopyablePre>}</details>
      <button className="btn sm" style={{ marginTop: 10 }} onClick={() => window.dispatchEvent(new CustomEvent('dsh:navigate', { detail: 'board' }))}>{ui.t('output.workspace')}</button>
    </div>
  )
}
