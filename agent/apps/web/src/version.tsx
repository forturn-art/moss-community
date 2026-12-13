import { useEffect, useRef, useState } from 'react'
import { getToken } from './auth'
import { BRAND_NAME } from './BrandLogo'

type Release = { version: string; date: string; added: string[]; changed: string[]; fixed: string[] }

export function FrontReleaseNotes() {
  const dialog = useRef<HTMLDialogElement>(null)
  const request = useRef<AbortController | null>(null)
  const [notes, setNotes] = useState<{current_version: string; releases: Release[]} | null>(null)
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading')
  useEffect(() => () => request.current?.abort(), [])
  const read = async () => {
    request.current?.abort()
    const controller = new AbortController(), token = getToken()
    request.current = controller
    setStatus('loading'); setNotes(null)
    try {
      const response = await fetch('/api/v1/me/release-notes', {signal:controller.signal, headers:{Authorization:`Bearer ${token}`}})
      const body = await response.json()
      if (!response.ok || typeof body.current_version !== 'string' || !Array.isArray(body.releases)) throw Error()
      if (!controller.signal.aborted && token === getToken()) { setNotes(body); setStatus('ready') }
    } catch { if (!controller.signal.aborted && token === getToken()) setStatus('error') }
  }
  const release = notes?.releases.find(row => row.version === notes.current_version)
  return <><AppVersionBadge onViewUpdates={() => { dialog.current?.showModal(); void read() }}/>
    <dialog ref={dialog} className="front-release-notes" aria-label="版本更新" onClose={() => request.current?.abort()}>
      <header><h2>版本更新</h2><form method="dialog"><button className="btn sm" autoFocus>关闭</button></form></header>
      {status === 'loading' && <p role="status">正在读取更新说明…</p>}
      {status === 'error' && <p role="alert">暂时无法读取更新说明。 <button className="btn sm" onClick={() => void read()}>重试</button></p>}
      {status === 'ready' && <><p>当前运行版本：v{notes?.current_version}</p>{release ? <><p>{release.date}</p>{(['added','changed','fixed'] as const).map((key,i) => Array.isArray(release[key]) && release[key].length > 0 && <section key={key}><h3>{['新增','改进','修复'][i]}</h3><ul>{release[key].map((line,j) => <li key={j}>{line}</li>)}</ul></section>)}</> : <p>当前版本尚未登记更新说明。</p>}</>}
    </dialog></>
}

// 应用版本徽标：从 /api/health 读版本号（唯一真源 apps/server/app/version.py）。
// 界面明显展示，让团队随时知道当前版本。渲染为 `v0.6.1` 这种形式。
export function AppVersionBadge({onViewUpdates}: {onViewUpdates?: () => void} = {}) {
  const [v, setV] = useState('')
  useEffect(() => {
    fetch('/api/health')
      .then((r) => r.json())
      .then((d) => setV(d?.version || ''))
      .catch(() => setV(''))
  }, [])
  if (!v) return null
  return onViewUpdates
    ? <button type="button" className="app-version front-version-button" onClick={onViewUpdates} title="查看版本更新" aria-label={`查看 v${v} 版本更新`}>v{v}<sup aria-hidden="true">•</sup></button>
    : <span className="app-version" title={BRAND_NAME}>v{v}</span>
}
