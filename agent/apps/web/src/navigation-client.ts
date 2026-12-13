import { getToken } from './auth'
import { parseNavigationSnapshot, type NavigationSnapshot } from './navigation-contract'

export type NavigationRequest = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>

export class NavigationRequestError extends Error {
  constructor(message: string, readonly status?: number, readonly code?: string) {
    super(message)
    this.name = 'NavigationRequestError'
  }
}

export async function fetchNavigationSnapshot(request: NavigationRequest = fetch, token = getToken(), signal?: AbortSignal): Promise<NavigationSnapshot> {
  const response = await request('/api/v1/navigation', {
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
    signal,
  })
  const payload = await response.json().catch(() => null)
  if (!response.ok) {
    const error = payload && typeof payload === 'object' && 'error' in payload
      ? (payload as { error?: { code?: unknown; message?: unknown } }).error
      : undefined
    const message = error && typeof error.message === 'string' ? error.message : `导航读取失败（HTTP ${response.status}）`
    const code = error && typeof error.code === 'string' ? error.code : undefined
    throw new NavigationRequestError(message, response.status, code)
  }
  const snapshot = parseNavigationSnapshot(payload)
  if (!snapshot) throw new NavigationRequestError('导航响应格式不正确')
  return snapshot
}
