import { useEffect, useState } from 'react'

type Change = { summary: string; reason: string; files: string[] }
type Source = {
  id: string; name: string; author: string; source_kind: string; repository_url: string; revision_url: string
  source_path: string; source_version: string | null; commit: string | null; source_sha256: string | null
  license: string; relation: string; usage: string; reviewed_at: string; adopted_at: string | null
  changes: Record<'adopted' | 'modified' | 'excluded' | 'preserved', Change[]>
}
type Snapshot = { plugin_id: string; plugin_version: string; manifest_sha256: string; registered_at?: string; development_sources: { sources: Source[] } | null }
type Response = { plugin_id: string; registered: Snapshot | null; loaded: Snapshot | null; history: Snapshot[] }
type Request = (url: string, init?: RequestInit) => Promise<Response>

function safeLink(value: string) {
  try {
    const url = new URL(value)
    return url.protocol === 'https:' && !url.username && !url.password ? value : undefined
  } catch { return undefined }
}

function SourceSnapshot({ snapshot }: { snapshot: Snapshot }) {
  const sources = snapshot.development_sources?.sources || []
  return <>
    {sources.length === 0 && <p className="muted">未登记来源，不能据此判断是否完全自研。</p>}
    {sources.map(source => <div key={source.id} style={{ marginTop: 12 }}>
      <strong>{source.name}</strong><span className="muted"> · {source.author} · {source.relation}</span>
      <p>{source.usage}</p>
      <dl className="asset-facts">
        <div><dt>来源版本</dt><dd>{source.source_version || '未提供'}</dd></div>
        <div><dt>许可证</dt><dd>{source.license}</dd></div>
        <div><dt>分析时间</dt><dd>{source.reviewed_at}</dd></div>
        <div><dt>实际采用时间</dt><dd>{source.adopted_at || '尚未登记'}</dd></div>
      </dl>
      <p>{safeLink(source.revision_url) ? <a href={safeLink(source.revision_url)} target="_blank" rel="noopener noreferrer">查看来源原文</a> : <span className="muted">原文链接不可用</span>}</p>
      <details>
        <summary>核心改动</summary>
        {([['adopted', '采用'], ['modified', '修改'], ['excluded', '排除'], ['preserved', '原有保留']] as const).map(([kind, label]) => <div key={kind} style={{ marginTop: 12 }}>
          <strong>{label}</strong>
          {source.changes[kind].length === 0 ? <p className="muted">未登记条目</p> : <ul>{source.changes[kind].map((change, index) => <li key={index}>
            {change.summary} — {change.reason}<div className="muted">{change.files.join('、')}</div>
          </li>)}</ul>}
        </div>)}
      </details>
      <details style={{ marginTop: 12 }}>
        <summary>固定依据</summary>
        <p>来源文件：{source.source_path}</p><p>Commit：{source.commit || '未提供'}</p><p>来源 SHA256：{source.source_sha256 || '未提供'}</p>
        {safeLink(source.repository_url) && <a href={safeLink(source.repository_url)} target="_blank" rel="noopener noreferrer">查看来源仓库</a>}
      </details>
    </div>)}
    <details style={{ marginTop: 12 }}>
      <summary>本插件清单指纹</summary>
      <p>{snapshot.manifest_sha256}</p><p className="muted">仅用于区分清单快照，不代表完整代码包或运行内存。</p>
    </details>
  </>
}

export function PluginDevelopmentSources({ pluginId, request }: { pluginId: string; request: Request }) {
  const [data, setData] = useState<Response | null>(null)
  const [error, setError] = useState(false)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    setData(null); setError(false)
    request(`/api/v1/plugins/${encodeURIComponent(pluginId)}/development-sources`, { signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setData(result) })
      .catch(() => { if (!controller.signal.aborted) setError(true) })
    return () => controller.abort()
  }, [pluginId, request, attempt])
  const current = data?.loaded || data?.registered
  const differs = data?.loaded && data?.registered && data.loaded.manifest_sha256 !== data.registered.manifest_sha256
  return <section aria-label="开发来源与改编" style={{ marginTop: 20, overflowWrap: 'anywhere' }}>
    <div className="cfg-label">开发来源与改编</div>
    {error ? <div className="asset-notice asset-error" role="alert">读取来源失败，其他治理信息仍可查看。 <button type="button" className="btn sm" onClick={() => setAttempt(value => value + 1)}>重试</button></div> : !data ? <p className="muted" role="status">正在读取来源…</p> : <>
      <p>实际装载：{data.loaded ? `v${data.loaded.plugin_version}` : '当前未装载或旧装载记录未知'} · 当前登记：{data.registered ? `v${data.registered.plugin_version}` : '未知'}</p>
      {differs && <p className="muted">登记版本与实际装载不同，以下展示实际装载版本的来源。</p>}
      {!data.loaded && current && <p className="muted">以下为已登记清单，尚不能证明该版本正在运行。</p>}
      {current ? <SourceSnapshot snapshot={current}/> : <p className="muted">未登记来源。</p>}
      <details style={{ marginTop: 12 }}>
        <summary>历史交付版本（{data.history.length}）</summary>
        {data.history.slice().reverse().map(snapshot => <details key={`${snapshot.plugin_version}:${snapshot.manifest_sha256}`} style={{ marginTop: 12 }}>
          <summary>v{snapshot.plugin_version} · 登记时间 {snapshot.registered_at || '未知'}</summary>
          <SourceSnapshot snapshot={snapshot}/>
        </details>)}
      </details>
    </>}
  </section>
}
