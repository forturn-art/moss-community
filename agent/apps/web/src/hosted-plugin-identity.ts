/** Retry identity reads only; never replay business operations. */
type Runtime = {state?: string; version?: string}
type Options = {
  signal: AbortSignal
  ensureCurrent: () => void
  request: (path: string, signal: AbortSignal) => Promise<Response>
  wait?: (ms: number, signal: AbortSignal) => Promise<void>
}
function waitForStartup(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    signal.throwIfAborted()
    const abort = () => { clearTimeout(timer); reject(signal.reason) }
    const timer = setTimeout(() => { signal.removeEventListener('abort', abort); resolve() }, ms)
    signal.addEventListener('abort', abort, {once: true})
  })
}
export async function loadHostedIdentity(identityPath: string, contextPath: string, options: Options) {
  const delays = [1000, 2000, 3000, 3000, 3000]
  const readIdentity = () => options.request(identityPath, AbortSignal.any([options.signal, AbortSignal.timeout(5000)]))
  let retriedTimeout = false
  for (let attempt = 0; ; attempt++) {
    options.signal.throwIfAborted(); options.ensureCurrent()
    let response: Response
    try { response = await readIdentity() }
    catch (error) {
      options.signal.throwIfAborted(); options.ensureCurrent()
      if (retriedTimeout || !(error instanceof DOMException) || error.name !== 'TimeoutError') throw error
      retriedTimeout = true
      response = await readIdentity()
    }
    options.signal.throwIfAborted(); options.ensureCurrent()
    if (response.ok) return {response, failureBody: undefined, runtime: undefined}
    const failureBody = await response.json().catch(() => ({}))
    let runtime: Runtime | undefined
    if (response.status === 503) {
      try {
        const context = await options.request(contextPath, AbortSignal.any([options.signal, AbortSignal.timeout(5000)]))
        if (context.ok) runtime = (await context.json())?.runtime
      } catch { /* No verified startup state: retain original failure. */ }
    }
    options.signal.throwIfAborted(); options.ensureCurrent()
    if (response.status !== 503 || runtime?.state !== 'starting' || attempt >= delays.length) {
      return {response, failureBody, runtime}
    }
    await (options.wait || waitForStartup)(delays[attempt], options.signal)
  }
}
