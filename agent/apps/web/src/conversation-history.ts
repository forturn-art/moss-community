/** Read-only, bounded recovery. Never submits a chat or changes stored records. */
/** Recover only the host's saved native analysis envelope; never validate or complete a run. */
export function restoreLegacyAnalysisBody(content: string, meta: any): string {
  if (meta?._conversation_office !== true || meta.execution_mode?.id !== 'dsh_native'
      || !Array.isArray(meta.analysis?.steps)) return content
  const steps = meta.analysis.steps.filter((step: any) => step?.status !== 'cancelled'
    && !step?.artifact_ids?.length && (step?.objective_id || (step?.status === 'done' && step?.action === 'read')))
  const ids = steps.map((step: any) => step.id)
  if (!ids.length || ids.some((id: any) => typeof id !== 'string' || !id)
      || new Set(ids).size !== ids.length) return content
  try {
    const body = JSON.parse(content)
    if (!body || typeof body !== 'object' || Array.isArray(body)
        || Object.keys(body).some(key => !['introduction', 'sections', 'conclusion'].includes(key))
        || !Array.isArray(body.sections) || body.sections.length !== ids.length) return content
    const supplied = new Set<string>()
    for (const section of body.sections) {
      if (!section || typeof section !== 'object' || Array.isArray(section)
          || Object.keys(section).some(key => !['step_id', 'text'].includes(key))
          || !ids.includes(section.step_id) || supplied.has(section.step_id)
          || typeof section.text !== 'string' || !section.text.trim()) return content
      supplied.add(section.step_id)
    }
    const parts = [body.introduction ?? '', ...body.sections.map((section: any) => section.text), body.conclusion ?? '']
    if (parts.some(part => typeof part !== 'string')) return content
    return parts.map(part => part.trim()).filter(Boolean).join('\n\n')
  } catch { return content }
}

export class HistoryReadError extends Error {
  constructor(public readonly status: number) {
    super(status === 401 ? '登录已失效，请重新登录后查看会话。' : status === 403 || status === 404
      ? '该会话不存在或已无访问权限。' : status === 422
      ? '会话记录返回格式异常，请重试。' : '会话记录暂时读取失败，请重试。')
  }
}

export async function readConversationHistory(url: string, signal: AbortSignal) {
  for (let attempt = 0; ; attempt++) {
    signal.throwIfAborted()
    try {
      const response = await fetch(url, {signal})
      if (!response.ok) throw new HistoryReadError(response.status)
      let data
      try { data = await response.json() } catch { throw new HistoryReadError(422) }
      if (!data || typeof data !== 'object' || !data.conversation || !Array.isArray(data.messages)) throw new HistoryReadError(422)
      return data
    } catch (error) {
      signal.throwIfAborted()
      const retryable = !(error instanceof HistoryReadError) || error.status === 404 || error.status >= 500
      if (attempt >= 2 || !retryable) throw error instanceof HistoryReadError ? error : new HistoryReadError(0)
      await new Promise<void>((resolve, reject) => {
        const done = () => { signal.removeEventListener('abort', abort); resolve() }
        const timer = setTimeout(done, 250 * (attempt + 1))
        const abort = () => { clearTimeout(timer); signal.removeEventListener('abort', abort); reject(signal.reason) }
        signal.addEventListener('abort', abort, {once: true})
        if (signal.aborted) abort()
      })
    }
  }
}

function unescapeHtmlText(value: string): string {
  return value.replace(/&(?:amp|lt|gt|quot|#39|#x27);/gi, entity => ({
    '&amp;': '&', '&lt;': '<', '&gt;': '>', '&quot;': '"', '&#39;': "'", '&#x27;': "'",
  }[entity.toLowerCase()] || entity))
}

function markdownText(value: string): string {
  return value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/[\\`*_{}\[\]()#+.!|~-]/g, '\\$&')
}

function safeHttpUrl(value: string): string | null {
  if (!/^https?:\/\//i.test(value) || /[\s<>"'`]/.test(value)) return null
  try {
    const parsed = new URL(value)
    const authority = value.match(/^https?:\/\/([^/?#]*)/i)?.[1] || ''
    if (!['http:', 'https:'].includes(parsed.protocol) || !parsed.hostname || authority.includes('@') || parsed.username || parsed.password) return null
    return value.replace(/>/g, '%3E')
  } catch { return null }
}

/** Convert only the exact legacy link-list tail; never enables raw HTML rendering. */
export function restoreLegacyNewsLinks(content: string): string {
  const marker = '\n\n相关文章链接：'
  const index = content.lastIndexOf(marker)
  if (index < 0) return content
  const tail = content.slice(index + marker.length).replace(/^\n+/, '')
  if (!tail) return content
  const lines = tail.split('\n')
  const links: string[] = []
  for (const line of lines) {
    const match = line.match(/^<a href="([^"]+)" target="_blank" rel="noopener">([^<]*)<\/a>$/)
    if (!match) return content
    const url = safeHttpUrl(unescapeHtmlText(match[1]))
    if (!url) return content
    const title = markdownText(unescapeHtmlText(match[2]))
    links.push(`[${title}](<${url}>)`)
  }
  return content.slice(0, index) + marker + '\n' + links.join('\n')
}

function nonNegativeNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0
}

/** Server total includes new deliveries; add only legacy persisted deliveries. */
export function historyTotalDurationMs(serverTotal: unknown, messages: Array<{meta?: unknown}>): number {
  let total = nonNegativeNumber(serverTotal) ? serverTotal : 0
  for (const message of messages) {
    if (typeof message.meta !== 'string') continue
    try {
      const meta = JSON.parse(message.meta)
      if (meta?.plugin_delivery === true && meta.duration_counted !== true && nonNegativeNumber(meta.duration_ms)) total += meta.duration_ms
    } catch { /* malformed history metadata contributes nothing */ }
  }
  return total
}

/** Only a known plugin-delivery footer after a table row needs this missing block break. */
export function restoreNewsBlockBreaks(content: string): string {
  return content.replace(/(\|[^\n]*\|)\n(采集提示：\n)/g, '$1\n\n$2')
}

/** User attachment references are persisted IDs; filenames never identify files. */
export function restoreUserAttachments(rawMeta: unknown): {id: string; name: string}[] {
  if (typeof rawMeta !== 'string' || !rawMeta) return []
  try {
    const meta = JSON.parse(rawMeta)
    if (!meta || typeof meta !== 'object' || !Array.isArray(meta.attachments)) return []
    const seen = new Set<string>()
    return meta.attachments.flatMap((item: unknown) => {
      if (!item || typeof item !== 'object') return []
      const ref = item as {file_id?: unknown; name?: unknown}
      if (typeof ref.file_id !== 'string' || !ref.file_id.trim() || typeof ref.name !== 'string' || !ref.name.trim() || seen.has(ref.file_id)) return []
      seen.add(ref.file_id)
      return [{id: ref.file_id, name: ref.name}]
    })
  } catch { return [] }
}
