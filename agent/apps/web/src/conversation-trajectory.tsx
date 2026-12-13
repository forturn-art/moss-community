import { useEffect, useRef, useState } from 'react'
import { getAccount, getToken } from './auth'
import {useTrajectoryMessages} from './localization/useTrajectoryMessages'
import {attachMessageDescriptor,readErrorBody} from '../../../packages/dsh-ui/messages.mjs'
import './document-workspace.css'

// Ben 2026-11-08：对话页头「轨迹」视图。只读复用公开的
// GET /api/v1/chat/traces/{cid}，按轮次渲染每步耗时/状态，不复制正文、
// 不发模型请求、不改会话与权限；旧消息无轨迹时明确说明，不伪造步骤。

const API = '/api/v1'

type TraceStep = { key?: string; label?: string; state?: string; elapsed?: number; detail?: string }
type TraceRow = { id?: string; message?: string; reason?: string; duration_ms?: number; trajectory?: TraceStep[]; created_at?: string }

const STEP_TONE: Record<string,string> = {ok:'is-done',success:'is-done',started:'is-running',error:'is-failed',done:'is-done',running:'is-running',partial:'is-partial',failed:'is-failed',denied:'is-failed',cancelled:'is-partial',interrupted:'is-partial'}

export function ConversationTrajectoryPane({ conversationId, active }: { conversationId: string | null; active: boolean }) {
  const ui=useTrajectoryMessages()
  const seconds=(value?:number)=>typeof value==='number'&&Number.isFinite(value)&&value>=0?ui.duration(value,value>=10?1:2):''
  const [rows, setRows] = useState<TraceRow[] | null>(null)
  const [error, setError] = useState<unknown>('')
  const [loading, setLoading] = useState(false)
  const request = useRef(0)

  useEffect(() => {
    if (!active) return
    if (!conversationId) { setRows([]); setError(''); return }
    const token = getToken()
    const account = getAccount()
    if (!token || !account?.id) { setRows([]); setError(ui.error('error.login')); return }
    const serial = ++request.current
    const controller = new AbortController()
    setLoading(true); setError('')
    fetch(`${API}/chat/traces/${encodeURIComponent(conversationId)}`, {
      headers: { Authorization: `Bearer ${token}` }, signal: controller.signal,
    }).then(async response => {
      if (serial !== request.current) return
      if (!response.ok) {
        const body=await readErrorBody(response,{signal:controller.signal})
        const original=new Error(response.status===404?'会话不存在或无权查看':`轨迹读取失败（${response.status}）`)
        const failure=attachMessageDescriptor(Object.assign(original,{status:response.status,httpStatus:response.status}),body)
        throw ui.error(response.status===404?'error.notFound':'error.http',response.status===404?{}:{status:response.status},failure)
      }
      const body = await response.json()
      if (controller.signal.aborted || serial!==request.current) return
      if (!Array.isArray(body)) throw ui.error('error.format')
      setRows(body as TraceRow[])
    }).catch((cause: unknown) => {
      if (serial !== request.current) return
      if ((cause as { name?: string })?.name === 'AbortError') return
      const message = cause instanceof Error ? cause.message : ''
      // Preserve the original Error and valid provider metadata until render.
      const original=cause instanceof Error?cause:undefined
      setError(/fetch|network|load failed/i.test(message)?ui.error('error.network',{},original):message?cause:ui.error('error.read',{},original))
      setRows(null)
    }).finally(() => { if (serial === request.current) setLoading(false) })
    return () => { controller.abort() }
  }, [active, conversationId])

  if (!active) return null
  if (loading) return <div className="trajectory-pane" role="status">{ui.t('pane.loading')}</div>
  if (error) return <div className="trajectory-pane" role="alert">{ui.resolve(error)}<p className="muted">{ui.t('pane.unaffected')}</p></div>
  if (!rows || rows.length === 0) return <div className="trajectory-pane" role="region" aria-label={ui.t('pane.title')}><p className="trajectory-empty">{ui.t('pane.empty')}</p><p className="muted">{ui.t('pane.emptyHint')}</p></div>

  return <div className="trajectory-pane" role="region" aria-label={ui.t('pane.title')}>
    <p className="trajectory-summary">{ui.t('pane.summary',{count:ui.number(rows.length)})}</p>
    {rows.map((row, index) => {
      // 只展示真实的执行步骤：原始流（chunk/native_event/run_started 等）没有 state，
      // 逐条铺开只会得到一串「执行 未知 0.00s」，故按有无 state 过滤，不伪造状态。
      const steps = (Array.isArray(row.trajectory) ? row.trajectory : [])
        .filter(step => !!step.state)
      return <section className="trajectory-round" key={row.id || index}>
        <header>
          <span className="trajectory-round-index">{ui.t('pane.round',{count:ui.number(index+1)})}</span>
          {row.message && <span className="trajectory-round-message" title={row.message} dir="auto">{row.message}</span>}
          {typeof row.duration_ms === 'number' && row.duration_ms >= 0 && <span className="trajectory-round-time">{seconds(row.duration_ms / 1000)}</span>}
        </header>
        {steps.length === 0
          ? <p className="muted">{ui.t('pane.noSteps')}</p>
          : <ol className="trajectory-steps">{steps.map((step, i) => {
              const raw = String(step.state || '')
              const state = {text:ui.state(raw),tone:STEP_TONE[raw]||''}
              return <li key={step.key || i} className={`trajectory-step ${state.tone}`}>
                <span className={`traj-dot ${state.tone}`} aria-hidden="true" />
                <span className="trajectory-step-label" dir="auto">{ui.label(step.label || step.key || ui.t('pane.step'))}</span>
                <span className="trajectory-step-state">{state.text}</span>
                {seconds(step.elapsed) && <span className="trajectory-step-time">{seconds(step.elapsed)}</span>}
                {step.detail && <span className="trajectory-step-detail" dir="auto">{step.detail}</span>}
              </li>
            })}</ol>}
        {row.reason && <p className="trajectory-round-reason" dir="auto">{row.reason}</p>}
      </section>
    })}
  </div>
}
