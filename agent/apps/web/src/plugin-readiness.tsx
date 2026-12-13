/** Common runtime gate; no plugin business, credentials or enable authority. */
import {useEffect, useRef, useState, type ReactNode} from 'react'
import {getAccount, getToken} from './auth'

const CHECK_TIMEOUT_MS = 15_000
const identity = () => JSON.stringify([getToken(), getAccount()?.id, getAccount()?.tenant_id])
const accountChangedMessage = '账号已变化，请重新进入插件。'
const messages: Record<string, string> = {
  stopped: '插件已停用，当前不能使用；配置与数据保留。',
  quarantined: '插件已隔离，当前不能使用；请在治理中查看原因。',
  failed: '插件启动失败，当前不能使用；请在治理中查看原因。',
  starting: '插件正在启动，请稍后重试。',
  PENDING: '插件正在等待依赖，当前不能使用；请在治理中查看状态。',
  LOADING: '插件正在加载，请稍后重试。',
  FAILED: '插件加载失败，当前不能使用；请在治理中查看原因。',
  UNLOADING: '插件正在卸载，当前不能使用。',
  DISPOSED: '插件已卸载，当前不能使用；配置与数据保留。',
}
type Props = {pluginId: string; state?: string; enabled?: boolean; request: (url: string, init?: RequestInit) => Promise<any>; children: ReactNode}
type Receipt = {state?: string; invocation_ready?: boolean; error?: string}

export function PluginReadiness(props: Props) {
  const owner = useRef(identity()).current
  // A new plugin/state must never render the preceding plugin's readiness receipt.
  return <ReadinessCheck key={JSON.stringify([props.pluginId, props.state, props.enabled])} {...props} owner={owner}/>
}

function ReadinessCheck({pluginId, state, enabled = true, request, children, owner}: Props & {owner: string}) {
  const requestRef = useRef(request)
  requestRef.current = request
  const [receipt, setReceipt] = useState<Receipt | null>(null)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    if (!enabled || (state !== undefined && state !== 'ACTIVE')) return
    let alive = true, inFlight = false, serial = 0
    let controller: AbortController | undefined
    let timer: ReturnType<typeof setTimeout> | undefined
    const clearTimer = () => {if (timer !== undefined) clearTimeout(timer); timer = undefined}
    const load = () => {
      // Duplicate notifications and inline request callbacks cannot extend a check's deadline.
      if (inFlight || !alive) return
      if (identity() !== owner) {setReceipt({error: accountChangedMessage}); return}
      const attempt = ++serial
      controller?.abort()
      const active = new AbortController()
      controller = active
      inFlight = true
      setReceipt(null)
      const finish = (result: Receipt) => {
        if (!alive || attempt !== serial || !inFlight) return
        inFlight = false
        clearTimer()
        setReceipt(identity() === owner ? result : {error: accountChangedMessage})
      }
      // Settle locally even if a request adapter ignores AbortSignal or never rejects.
      timer = setTimeout(() => {
        finish({error: '核对插件运行状态超时，请重试。'})
        active.abort()
      }, CHECK_TIMEOUT_MS)
      void (async () => {
        try {
          const data = await requestRef.current('/api/v1/hosted-plugins/' + encodeURIComponent(pluginId) + '/context', {signal: active.signal})
          if (typeof data?.runtime?.state !== 'string' || !data.runtime.state) throw Error('missing_runtime_state')
          finish({state: data.runtime.state, invocation_ready: data.runtime.invocation_ready})
        } catch (error: any) {
          const message = error?.status === 401 ? '登录已失效，请重新登录后进入插件。'
            : error?.status === 403 ? '当前账号无权使用此插件，请核对授权后重试。'
            : error?.status === 404 ? '未找到此插件的运行入口，请在治理中核对后重试。'
            : error?.name === 'AbortError' ? '插件运行状态核对已取消，请重试。'
            : '无法核对插件运行状态，请稍后重试。'
          finish({error: message})
        }
      })()
    }
    const changed = (event: Event) => {const id = (event as CustomEvent).detail; if (!id || id === pluginId) load()}
    const accountChanged = () => {
      if (identity() === owner) return
      serial++; inFlight = false; clearTimer(); controller?.abort()
      setReceipt({error: accountChangedMessage})
    }
    load()
    window.addEventListener('dsh:plugin-state-changed', changed)
    window.addEventListener('storage', accountChanged)
    return () => {
      alive = false; serial++; clearTimer(); controller?.abort()
      window.removeEventListener('dsh:plugin-state-changed', changed)
      window.removeEventListener('storage', accountChanged)
    }
  }, [pluginId, state, enabled, owner, retry])
  if (!enabled) return <>{children}</>
  if (identity() !== owner) return <p role="status">{accountChangedMessage}</p>
  const observed = state === 'ACTIVE' || state === undefined ? receipt?.state : state
  if (!receipt?.error && (['ready', 'degraded'].includes(observed || '') ||
      (observed === 'ACTIVE' && receipt?.invocation_ready === true))) return <>{children}</>
  return <div><p role="status">{receipt?.error || (observed
    ? messages[observed] || '插件尚未就绪，当前不能使用；请在治理中查看状态。'
    : '正在核对插件运行状态…')}</p>
    {receipt?.error && <button className="btn sm" onClick={() => {setReceipt(null); setRetry(n => n + 1)}}>重新核对运行状态</button>}
  </div>
}
