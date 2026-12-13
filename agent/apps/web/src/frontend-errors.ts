export const frontendErrorPath = '/api/v1/frontend-errors'

type FrontendError = {
  kind: 'browser' | 'api' | 'plugin' | 'conversation'
  area: string
  code: string
  run_id?: string
}

const conversationCodes = new Set([
  'execution_error', 'model_protocol', 'final_delivery_invalid', 'record_storage',
  'conversation_worker_failed', 'timeout', 'model_request_limit_exhausted', 'budget_exhausted',
  'model_unavailable', 'provider_rate_limit', 'no_result',
])
const expectedPluginCodes = new Set([
  'invalid_input', 'invalid_arguments', 'validation_failed', 'validation_error',
  'forbidden', 'unauthenticated', 'not_found', 'cancelled', 'conflict',
  'permission_denied', 'revision_conflict', 'stale_revision', 'already_exists',
])

function browserCode(error: unknown, fallback: string) {
  if (error instanceof TypeError) {
    return error.message.includes('crypto.randomUUID is not a function') ? 'crypto_uuid_unavailable' : 'type_error'
  }
  if (error instanceof ReferenceError) return 'reference_error'
  if (error instanceof SyntaxError) return 'syntax_error'
  if (error instanceof RangeError) return 'range_error'
  return fallback
}

export function frontendErrorEvent(origin: string, event: Pick<ErrorEvent, 'filename' | 'error'>): FrontendError | undefined {
  if (!event.error && !event.filename) return
  if (event.filename) {
    try { if (new URL(event.filename, origin).origin !== origin) return }
    catch { return }
  }
  return {kind: 'browser', area: 'page', code: browserCode(event.error, 'script_error')}
}

export function conversationErrorCode(outcome: string, failure: {code?: string} | undefined, terminal: boolean, hadError = false) {
  if (!terminal || !(outcome === 'failed' || (outcome === 'legacy' && (hadError || failure)))) return
  return failure?.code && conversationCodes.has(failure.code) ? failure.code : 'execution_error'
}

export function pluginErrorCode(body: {ok?: boolean, error?: {code?: string}} | undefined) {
  if (body?.ok === false && !expectedPluginCodes.has(body.error?.code || '')) return 'plugin_failed'
}

let report: ((event: FrontendError) => void) | undefined

export function reportFrontendError(event: FrontendError) {
  report?.(event)
}

export function reportPageError(error: unknown) {
  reportFrontendError({kind: 'browser', area: 'page', code: browserCode(error, 'page_render_failed')})
}

export function installFrontendErrorReporting(send: typeof fetch, getToken: () => string) {
  let owner = ''
  let sending = false
  let retry: ReturnType<typeof setTimeout> | undefined
  const pending = new Map<string, FrontendError>()
  const recent = new Map<string, number>()
  const syncOwner = () => {
    const current = getToken()
    if (owner !== current) {
      owner = current
      pending.clear()
      recent.clear()
    }
    return current
  }
  const flush = async () => {
    clearTimeout(retry)
    retry = undefined
    const token = syncOwner()
    const item = pending.entries().next().value
    if (!token || !item || sending) return
    sending = true
    const [key, event] = item
    try {
      const response = await send(frontendErrorPath, {
        method: 'POST', headers: {'Content-Type': 'application/json', Authorization: 'Bearer ' + token},
        body: JSON.stringify(event), keepalive: true, cache: 'no-store', redirect: 'error',
      })
      if (token === syncOwner() && (response.status === 202 || (response.status >= 400 && response.status < 500))) {
        pending.delete(key)
      }
    } catch {
      // This is the reporting transport itself. Keep the event for an online retry.
    } finally {
      sending = false
      if (pending.size) retry = setTimeout(() => { void flush() }, 8000)
    }
  }
  report = event => {
    if (!syncOwner() || pending.size >= 32) return
    const key = JSON.stringify(event)
    const now = Date.now()
    for (const [seen, at] of recent) if (now - at > 60000) recent.delete(seen)
    if (recent.has(key) || recent.size >= 64) return
    pending.set(key, event)
    recent.set(key, now)
    if (!retry) void flush()
  }
  window.addEventListener('error', event => {
    const value = frontendErrorEvent(window.location.origin, event)
    if (value) reportFrontendError(value)
  })
  window.addEventListener('unhandledrejection', event => {
    if (event.reason?.name !== 'AbortError') {
      reportFrontendError({kind: 'browser', area: 'page', code: browserCode(event.reason, 'promise_rejected')})
    }
  })
  window.addEventListener('online', () => { void flush() })
}
