import { useEffect, useRef, useState, type ReactNode } from 'react'
import { clearAuth, getToken } from './auth'
import './platforms-page.css'

type Props = { ticket: string, logout: boolean, renderLogin: (done: () => void) => ReactNode }
const messages: Record<string, string> = {
  invalid_grant: '这个登录链接已过期，请从原平台重新进入。',
  invalid_request: '当前浏览器无法继续这次登录，请从原平台重新进入。',
  access_denied: '当前账号尚未获得这个平台的访问权。请联系对应平台的授权管理员。',
  different_session: '浏览器当前已切换账号。请回到原平台，使用对应账号退出。',
  identity_service_unconfigured: '统一身份服务暂不可用，请稍后从原平台重试。',
}

export function IdentityFlow({ticket, logout, renderLogin}: Props) {
  const [loggedIn, setLoggedIn] = useState(() => Boolean(getToken()))
  const [error, setError] = useState('')
  const started = useRef(false)
  const working = useRef(false)
  const [busy, setBusy] = useState(false)
  async function proceed(cancel = false) {
    if (working.current) return
    working.current = true
    setBusy(true); setError('')
    const token = getToken()
    try {
      const response = await fetch('/api/v1/identity/'+(logout ? 'end' : 'continue'), {
        method:'POST', credentials:'same-origin',
        headers:{'Content-Type':'application/json', ...(token ? {Authorization:'Bearer '+token} : {})},
        body:JSON.stringify({ticket,cancel}),
      })
      const data = await response.json()
      if (getToken() !== token) {
        setError('当前账号已变化，请从原平台重新进入。')
        return
      }
      if (response.status === 401 && data.error === 'login_required') {
        clearAuth(); started.current = false; setLoggedIn(false)
        if (logout) setError('请在发起这次登录的 APP 浏览器中确认退出。')
        return
      }
      if (!response.ok) {
        setError(messages[data.error] || '本次操作未完成，请回到原平台重新进入。')
        return
      }
      if (logout) clearAuth()
      window.location.replace(data.redirect_uri)
    } catch {
      setError('无法连接统一身份服务，请稍后重试。')
    } finally {
      working.current = false; setBusy(false)
    }
  }
  useEffect(() => {
    if (loggedIn && !logout && !started.current) { started.current = true; void proceed() }
  }, [loggedIn, logout, ticket])
  if (!loggedIn && !logout && !error) return <>{renderLogin(() => setLoggedIn(true))}
    <div className="identity-cancel"><button type="button" disabled={busy} onClick={() => void proceed(true)}>取消并返回原平台</button></div></>
  const loginTitle = error ? '无法进入业务平台' : '正在进入业务平台'
  return <main className="identity-status">
    <h1>{logout ? '退出本次统一登录' : loginTitle}</h1>
    <p role={error ? 'alert' : 'status'}>{error || (logout
      ? loggedIn ? '本次 APP 登录关联的站点会话将一起结束。' : '本浏览器当前没有有效的 APP 登录。'
      : '正在核对当前账号、租户和平台授权。')}</p>
    {logout && !error && <button disabled={busy} onClick={() => void proceed()}>{loggedIn ? '确认退出' : '返回原平台'}</button>}
    {error && !logout && <button disabled={busy} onClick={() => void proceed(true)}>返回原平台</button>}
    {(error || logout) && <a href="/">返回 APP</a>}
  </main>
}
