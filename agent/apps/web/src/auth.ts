import {clearOriginalTurnControls} from './conversation-terminal'
import {EXPLICIT_PERMISSIONS} from './perms'
// 认证上下文：令牌 + 账号（localStorage 持久化），供登录 / 鉴权 / 菜单显隐使用。
const TOKEN_KEY = 'dsh_token'
const ACCOUNT_KEY = 'dsh_account'

export interface AuthAccount {
  id: string
  username: string
  name: string
  tenant_id: string
  permissions: string[]
  phone?: string
  email?: string
  phone_confirmed?: boolean
  email_confirmed?: boolean
  authorization_expires_at?: string | null
  session_expires_at?: string | null
}

export function getToken(): string {
  return localStorage.getItem(TOKEN_KEY) || ''
}

export function getAccount(): AuthAccount | null {
  try {
    return JSON.parse(localStorage.getItem(ACCOUNT_KEY) || 'null')
  } catch {
    return null
  }
}

export function setAuth(token: string, account: AuthAccount): void {
  const previous=getAccount()
  const changed=getToken()!==token||previous?.id!==account.id||previous?.tenant_id!==account.tenant_id
  if(changed)clearOriginalTurnControls()
  localStorage.setItem(TOKEN_KEY, token)
  localStorage.setItem(ACCOUNT_KEY, JSON.stringify(account))
  if(changed && typeof window!=='undefined')window.dispatchEvent(new Event('dsh-auth-changed'))
}

export function clearAuth(): void {
  clearOriginalTurnControls()
  localStorage.removeItem(TOKEN_KEY)
  localStorage.removeItem(ACCOUNT_KEY)
  if(typeof window!=='undefined')window.dispatchEvent(new Event('dsh-auth-changed'))
}

// Explicit user logout revokes the session using the token captured before local identity is removed.
export function revokeSessionAndClearAuth(): Promise<boolean> {
  const token = getToken()
  let revocation: Promise<boolean> = Promise.resolve(false)
  if (token) {
    try {
      revocation = fetch('/api/v1/auth/logout', {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
        keepalive: true,
      }).then(response => response.ok).catch(() => false)
    } catch {
      revocation = Promise.resolve(false)
    }
  }
  clearAuth()
  return revocation
}

export function hasPermission(perm: string): boolean {
  const a = getAccount()
  const perms = a?.permissions || []
  return perms.includes(perm) || (!EXPLICIT_PERMISSIONS.has(perm) && perms.includes('platform:admin'))
}

// Backend entry follows configured management grants, not a hard-coded admin title.
export function canManageAccounts(): boolean {
  return ['account:manage', 'account:manage_tenant'].some(hasPermission)
}
export function canManageGroups(): boolean {
  return ['group:manage', 'group:manage_tenant', 'org:manage'].some(hasPermission)
}
export function canAccessAdmin(): boolean {
  return hasPermission('tenant:admin') || hasPermission('tenant:manage') || canManageAccounts() || canManageGroups() || hasPermission('audit:read')
}
