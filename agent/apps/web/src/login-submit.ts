/**
 * 清单第 2 项（2026-11-10）：登录提交的单次保护与迟到响应失效。
 *
 * 旧实现 App.tsx 的 doLogin 只靠 busy 禁用按钮，Enter 仍可重复提交；
 * 且请求无代次/取消绑定，A 慢 B 快时旧响应会 setAuth 覆盖新账号，
 * 退出后迟到的响应也会恢复登录。
 *
 * 这里把逻辑抽成可注入的纯函数，便于隔离测试反例与正常行为对照：
 * - 单次进行中保护：同一代次内并发提交只发一次请求（覆盖按钮与 Enter）。
 * - 代次绑定：请求发起时记录 ctx.getGeneration()；响应回来与退出/卸载后
 *   的代次不一致即丢弃，不写认证。
 * - invalidate() 由退出/卸载/切换账号调用，同时释放进行中锁，允许新一轮提交。
 */
export type LoginChallenge = { id: string; image: string; audio: string }
export type LoginVerification = { challenge_id: string; challenge_answer: string }
type LoginPrompt = { challenge: LoginChallenge | null; retryAfter: number; message: string }

function loginPrompt(detail: unknown): LoginPrompt | null {
  if (!detail || typeof detail !== 'object') return null
  const row = detail as { code?: string; message?: string; challenge?: LoginChallenge; retry_after?: number }
  if (row.code === 'login_challenge_required' && typeof row.challenge?.id === 'string'
      && row.challenge.image?.startsWith('data:image/png;base64,') && row.challenge.audio?.startsWith('data:audio/wav;base64,')) {
    return { challenge: row.challenge, retryAfter: 0, message: row.message || '请完成验证后继续。' }
  }
  if (row.code === 'login_retry_later' && Number.isInteger(row.retry_after) && row.retry_after! > 0) {
    return { challenge: null, retryAfter: Math.min(row.retry_after!, 30), message: row.message || '请稍后重试。' }
  }
  return null
}

export interface LoginSubmitContext {
  getGeneration: () => number
  setAuth: (token: string, account: unknown) => void
  onLogin: (account: unknown) => void | Promise<void>
  onEnter?: (mode: string) => void
  /** 提交前的输入校验；返回 false 则不发起请求。 */
  validate?: (username: string, password: string) => boolean
  /** 登录失败时的错误展示。 */
  onError?: (message: string, status?: number, code?: string) => void
  onPrompt?: (prompt: LoginPrompt) => void
  /** 进行中状态回调（用于按钮 disabled）。 */
  onBusy?: (busy: boolean) => void
}

/** 与原生 fetch / window.fetch 结构兼容，便于注入真实 fetch 或测试桩。 */
export type LoginFetch = typeof fetch

export function createLoginSubmitter(
  ctx: LoginSubmitContext,
  fetchStub: LoginFetch,
): (username: string, password: string, keepLogin?: boolean, verification?: LoginVerification) => Promise<void> {
  let inFlight = false
  let inFlightGeneration = -1

  return async function submit(username: string, password: string, keepLogin = true, verification?: LoginVerification): Promise<void> {
    const generation = ctx.getGeneration()
    // 单次进行中保护：同一代次内重复提交（连续 Enter / 连点按钮）直接忽略。
    if (inFlight && inFlightGeneration === generation) return
    if (ctx.validate && !ctx.validate(username, password)) return
    if (!username.trim() || !password) return

    inFlight = true
    inFlightGeneration = generation
    ctx.onBusy?.(true)
    try {
      const res = await fetchStub('/api/v1/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: username.trim(), password, keep_login: keepLogin, ...verification }),
      })
      // 代次校验：退出、卸载或切换账号后，旧响应一律丢弃，不写认证。
      if (ctx.getGeneration() !== generation) return
      const d = await res.json().catch(() => ({}))
      if (ctx.getGeneration() !== generation) return
      if (!res.ok) {
        const detail = (d as { detail?: unknown }).detail
        const prompt = loginPrompt(detail)
        if (prompt && ctx.onPrompt) ctx.onPrompt(prompt)
        else ctx.onError?.(typeof detail === 'string' ? detail : prompt?.message || '登录失败', res.status,
                            res.headers.get('X-DSH-Login-Error') ?? undefined)
        return
      }
      const sessionAccount = {
        ...(d as any).account,
        ...(typeof (d as any).session_expires_at === 'string' ? { session_expires_at: (d as any).session_expires_at } : {}),
        ...(typeof (d as any).authorization_expires_at === 'string' ? { authorization_expires_at: (d as any).authorization_expires_at } : {}),
      }
      if (ctx.getGeneration() !== generation) return
      ctx.setAuth((d as any).token, sessionAccount)
      if (ctx.getGeneration() !== generation) return
      await ctx.onLogin(sessionAccount)
    } catch (e) {
      if (ctx.getGeneration() === generation) ctx.onError?.(String(e))
    } finally {
      // busy 是纯 UI 状态：无论代次是否已变（如 onLogin 内递增），
      // 本轮结束都要释放，否则按钮会永久停在「登录中」。
      if (inFlightGeneration === generation) inFlight = false
      ctx.onBusy?.(false)
    }
  }
}

/** 从 React 上下文绑定出 submitter；放在按需 chunk，避免污染首屏入口。 */
export function bindLoginSubmitter(deps: {
  getGeneration: () => number
  setAuth: (token: string, account: any) => void
  onLogin: (account: any) => void | Promise<void>
  onEnter: (mode: any) => void
  isMobile: boolean
  onError: (message: string, status?: number, code?: string) => void
  onPrompt: (prompt: LoginPrompt) => void
  onBusy: (busy: boolean) => void
}): (username: string, password: string, keepLogin?: boolean, verification?: LoginVerification) => Promise<void> {
  const submitter = createLoginSubmitter({
    getGeneration: deps.getGeneration,
    setAuth: deps.setAuth,
    onLogin: async (acct) => {
      await deps.onLogin(acct)
      if (deps.isMobile) deps.onEnter('front')
    },
    validate: (u, p) => Boolean(u.trim() && p),
    onError: deps.onError,
    onPrompt: deps.onPrompt,
    onBusy: deps.onBusy,
  }, (globalThis as typeof globalThis & { fetch: typeof fetch }).fetch)
  return submitter
}
