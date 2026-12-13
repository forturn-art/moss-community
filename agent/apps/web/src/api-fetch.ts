/**
 * 全局 fetch 包装：仅向「同源 + 受支持 API 路径」补 Authorization。
 * 清单第 1 项（2026-11-10）：旧实现仅凭 url.includes('/api/') 就加令牌，
 * 第三方地址命中也会带站内令牌。这里统一解析 string/URL/Request，
 * 按 origin 与路径前缀判定，遵循 Request/init 合并规则并保留显式鉴权。
 */
const API_PREFIXES = ['/api/v1/', '/api/health']

function resolveUrl(input: RequestInfo | URL, siteOrigin: string): { url: URL | null; sameOrigin: boolean } {
  let raw: string
  if (typeof input === 'string') raw = input
  else if (input instanceof URL) raw = input.href
  else if (typeof Request !== 'undefined' && input instanceof Request) raw = input.url
  else if (input && typeof (input as unknown as URL).href === 'string') raw = (input as unknown as URL).href
  else return { url: null, sameOrigin: false }
  try {
    const url = new URL(raw, siteOrigin)
    return { url, sameOrigin: url.origin === siteOrigin }
  } catch { return { url: null, sameOrigin: false } }
}

function isApi(url: URL | null): boolean {
  return !!url && API_PREFIXES.some(p => url.pathname === p.replace(/\/$/, '') || url.pathname.startsWith(p))
}

function mergeHeaders(input: RequestInfo | URL, init?: RequestInit): Headers {
  const headers = new Headers()
  if (typeof Request !== 'undefined' && input instanceof Request) input.headers.forEach((v, k) => headers.set(k, v))
  if (init?.headers) new Headers(init.headers).forEach((v, k) => headers.set(k, v))
  return headers
}

/** 安装包装；siteOrigin 可注入，便于隔离测试。 */
export function installApiFetch(
  origFetch: typeof fetch,
  getToken: () => string,
  siteOrigin: string = typeof location !== 'undefined' ? location.origin : 'http://localhost',
  onError?: (area: string, code: string) => void,
): typeof fetch {
  return function apiFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
    const token = getToken()
    const { url, sameOrigin } = resolveUrl(input, siteOrigin)
    if (!token || !sameOrigin || !isApi(url)) return origFetch(input as RequestInfo, init)
    const headers = mergeHeaders(input, init)
    if (!headers.has('Authorization')) headers.set('Authorization', `Bearer ${token}`)
    const result = origFetch(input as RequestInfo, { ...init, headers })
    if (!onError || !url || url.pathname === '/api/v1/frontend-errors') return result
    const route = url.pathname.split('/')[3]
    const area = route === 'chat' || route === 'conversation-runs' || route === 'conversations' ? 'conversation'
      : route === 'hosted-plugins' ? 'hosted_plugin' : route === 'files' ? 'files' : 'platform'
    return result.then(response => {
      if (response.status >= 500 && response.status <= 599 && token === getToken()) onError(area, 'http_' + response.status)
      return response
    }, error => {
      const cancelled = init?.signal?.aborted || (typeof Request !== 'undefined' && input instanceof Request && input.signal.aborted)
      if (!cancelled && error?.name !== 'AbortError' && token === getToken()) onError(area, 'network_error')
      throw error
    })
  }
}
