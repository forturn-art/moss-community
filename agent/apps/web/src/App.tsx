import {ModelSetupNotice} from './model-setup-notice'
import {useShellMessages} from './localization/useShellMessages'
import {useMobileMessages} from './localization/useMobileMessages'
import {MOBILE_BASE} from './localization/mobile.mjs'
import {SHELL_BASE} from './localization/shell.mjs'
import {useLocalization,usePlatformMessages} from './localization/useLocalization'
import {COMMON_BASE,LANGUAGE_NAMES} from './localization/common.mjs'
import type {Locale} from './localization/index.mjs'
import {ENTRY_BASE,registerEntry} from './localization/entry.mjs'
import {localizationHost} from './localization/browser'
import {useNavigationLocalization, navigationLabel, navigationChatLabel} from './localization/useNavigationLocalization'
import { ConversationShortcutSections, useConversationShortcuts } from './conversation-shortcuts'
import { FDE_PLATFORM, RemoteApplicationLink, type RemoteApplication } from './remote-application-navigation'
import { usePlatformDirectory } from './platforms-page'
import { jfetch } from './view-request'
import { WorkbenchView } from './tool-pages'
import { ConversationStatusIndicator } from './conversation-status'
import { canAccessAdmin } from './auth'
import {flushSync} from 'react-dom'
import {createRoot} from 'react-dom/client'
import {usePluginLeaveGuard} from './plugin-draft'
import {MOBILE_LAYOUT_CHANGE_EVENT,personalSettingsTarget,type PersonalSettingsTarget} from './personal-settings-ui'

import { AssetIcon, AssetEmpty, AssetNavToggle, ErrorBanner } from './asset-ui'
import { useUiMessages } from '../../../packages/dsh-ui/localization.tsx'
import { RetryablePage, PageLoadingState } from './retryable-page'
import { Fragment, Suspense, lazy, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { createTransientNotice } from '../../../packages/dsh-ui/notice.mjs'
const MarketReleasePage = lazy(() => import('./market-package-install').then(module => ({ default: module.MarketReleasePage })))
const FrontPrimaryRail = lazy(() => import('./front-shell').then(module => ({ default: module.FrontPrimaryRail })))
const FrontContextVersion = lazy(() => import('./front-shell').then(module => ({ default: module.FrontContextVersion })))

function ConversationOperationNotice({ message, floating = false }: { message: string; floating?: boolean }) {
  const target = useRef<HTMLDivElement>(null)
  const className = floating ? 'conversation-action-notice is-floating' : 'conversation-action-notice'
  useEffect(() => {
    if (!target.current) return
    const notice = createTransientNotice(target.current, {
      className, closeClassName: 'conversation-action-notice-close',
    })
    notice.show(message)
    return () => notice.destroy()
  }, [message, className])
  return <div ref={target} className={className} role="status" />
}
import { clearConversationDrafts, conversationDraftEpoch, conversationDraftOwnerKey, persistConversationDraftForReload, readConversationDraft, readConversationDraftFiles } from './conversation-draft'
import { buildUpdateBlockReason, IDLE_BUILD_UPDATE_ACTIVITY, useBuildUpdateMonitor, type BuildUpdateActivity, type BuildUpdateBlockReason, type BuildUpdateDraftSnapshot } from './build-update'
import { BrandLogo } from './BrandLogo'
import { useDialog, DialogProvider } from './dialog'
import { clearAuth, getAccount, getToken, revokeSessionAndClearAuth, setAuth, type AuthAccount } from './auth'
import { hostedProfessionalDefaultProject } from './hosted-professional-navigation'
import type {PromptState} from './mobile'
const MobileShell = lazy(() => import('./mobile'))
const ShellOverlayHost = lazy(() => import('./ShellOverlayHost'))
const CommandPalette = lazy(() => import('./command-palette'))
const HostedProfessionalCreateBridge = lazy(() => import('./hosted-professional-create').then(module => ({ default: module.HostedProfessionalCreateBridge })))
const HostedPluginSurfaceImplementation = lazy(() => import('./hosted-plugin-surface'))
function HostedPluginSurface(props:React.ComponentProps<typeof HostedPluginSurfaceImplementation>){
  const root=useRef<HTMLDivElement>(null),token=getToken(),account=getAccount()
  useLayoutEffect(()=>{if(!root.current||!token||!account?.id||!account.tenant_id)return;return registerDeclaredUiMountOwner(root.current,()=>JSON.stringify([token,account.tenant_id,account.id]))},[token,account?.tenant_id,account?.id])
  return <div ref={root} className="declared-ui-owner"><HostedPluginSurfaceImplementation {...props}/></div>
}
const ProfessionalConversationEntry = lazy(() => import('./professional-conversation-picker').then(module => ({ default: module.ProfessionalConversationEntry })))
import { isBoundProfessionalConversation, professionalConversationPayload, professionalConversationPlanTarget, professionalDisplayProfile, type ProfessionalDialogueBinding, type ProfessionalDialogueProfile } from './professional-dialogue-ui'
import { headerWorkbenchSlots, WorkbenchHeaderConsumer, WorkbenchSlot, useWorkbenchSlots, registerDeclaredUiMountRequests, registerDeclaredUiMountOwner } from './workbench-slot'
import { clearLegacyShellPreferences, clearShellLocation, readShellLocation, readShellUrl, saveShellLocation, syncShellUrl } from './shell-location'
import { resolveConversationNavigationTarget, resolveNewConversationProject } from './conversation-navigation'
import { mobileQueryOverride, resolveMobileRoute, type MobileRoute } from './mobile-navigation'
import { applyUiTheme, applyReadingPreferences, useScopedUiPreference } from './ui-preferences'
import { fetchNavigationSnapshot, NavigationRequestError } from './navigation-client'
import { workspaceModeEntries, selectWorkspaceMode, workspaceOwnsSidebar, defaultNavigationEntry, navigationEntries, navigationGroups, navigationRoute, NAVIGATION_CHANGE_EVENT, NAVIGATION_REFRESH_STORAGE_KEY, PLUGIN_DISPLAY_CHANGE_EVENT, type NavigationGroup, type NavigationSide, type NavigationSnapshot, type VisibleNavigationEntry } from './navigation-contract'
import { ContextActionMenu, isContextActionKey, type ContextActionItem } from './context-action-menu'
import { conversationCategories } from './navigation-contract'
const ConversationListPage = lazy(() => import('./conversation-list').then(module => ({ default: module.ConversationListPage })))
const ConversationShareDialog = lazy(() => import('./readonly-share').then(module => ({ default: module.ConversationShareDialog })))
const ReadonlyConversationSharePage = lazy(() => import('./readonly-share').then(module => ({ default: module.ReadonlyConversationSharePage })))
import { readFileTarget } from './readonly-attachment-preview'
const ReadonlyFilePage = lazy(() => import('./readonly-file').then(module => ({ default: module.ReadonlyFilePage })))
import { isConversationShareId, purgeProject, ProjectPurgeReceiptError, setConversationPinned, setConversationUnread } from './conversation-api'
import { copyText } from './clipboard'

// Shared presentation only: callers retain authentication, retry and navigation ownership.
void registerEntry(localizationHost.client)
function useEntryMessages(){return usePlatformMessages('platform.entry',ENTRY_BASE,registerEntry)}
function AnonymousLocaleChoice(){
  const text=useLocalization('platform.common',COMMON_BASE)
  const state=localizationHost.client.getLocale(),choice=localizationHost.client.getAnonymousLocale()
  if(state.status!=='active'||state.available_locales.length<2)return null
  const unavailable=Boolean(choice&&!state.available_locales.includes(choice))
  return <div className="entry-locale-choice">
    <label><span>{text('language.display')}</span><select data-testid="anonymous-locale" value={choice||''} onChange={event=>localizationHost.client.setAnonymousLocale(event.target.value?event.target.value as Locale:null)}>
      <option value="">{text('language.follow')}</option>
      {state.available_locales.map(locale=><option key={locale} value={locale}>{LANGUAGE_NAMES[locale]}</option>)}
      {unavailable&&choice&&<option value={choice} disabled>{LANGUAGE_NAMES[choice]}</option>}
    </select></label>
    {unavailable&&<span className="muted" role="status">{text('language.unavailable')}</span>}
  </div>
}
function renderAuthRestoreStatus({failed=false,error,onRetry,onLogout}:{failed?:boolean;error?:string;onRetry?:()=>void;onLogout:()=>void}) {
  return <AuthRestoreStatus failed={failed} error={error} onRetry={onRetry} onLogout={onLogout}/>
}
function AuthRestoreStatus({failed=false,error,onRetry,onLogout}:{failed?:boolean;error?:string;onRetry?:()=>void;onLogout:()=>void}) {
  const entry=useEntryMessages()
  return <main className="auth-restore-state" aria-label={entry('restore.label')} aria-busy={!failed}>
    <div className="auth-restore-content">
      <div className="auth-restore-heading">
        {!failed&&<span className="spinner" aria-hidden="true"/>}
        <h1>{failed?entry('restore.failed'):entry('restore.confirming')}</h1>
      </div>
      {failed?<ErrorBanner>{error || entry('restore.fallback')}</ErrorBanner>:<p className="muted" role="status">{entry('restore.hint')}</p>}
      <div className="auth-restore-actions">
        {failed&&onRetry&&<button type="button" className="btn primary sm" onClick={onRetry}>{entry('restore.retry')}</button>}
        <button type="button" className="btn sm" onClick={onLogout}>{entry('action.logout')}</button>
      </div>
    </div>
  </main>
}

type Mode = 'entry' | 'front' | 'admin'
type FrontView = 'chat' | 'board' | 'cap' | 'res' | 'lib' | 'kb' | 'set' | 'plugin' | 'conversation-list' | 'share' | 'file'
type AppMobileRoute = MobileRoute | 'conversation-list'
const APP_MOBILE_ROUTES = new Set<AppMobileRoute>(['chat', 'set', 'conversation-list'])
function resolveAppMobileRoute(view: string): AppMobileRoute { return APP_MOBILE_ROUTES.has(view as AppMobileRoute) ? view as AppMobileRoute : resolveMobileRoute(view) }
type AdminView = 'authorization' | 'ops' | 'tenant' | 'host' | 'acap' | 'ares' | 'tooladmin' | 'pub' | 'devledger' | 'cfg' | 'memory' | 'fde-testing' | 'pluginadmin'
type FullProfessionalPluginFront = { pluginId: string; conversationId: string; professionalProfile: ProfessionalDialogueBinding }
type PrivateRouteReturn = {
  mode: 'front' | 'admin'
  fview: FrontView
  frontEntryId: string | null
  pendingFrontPlugin: string | null
  aview: AdminView
  adminEntryId: string | null
  pendingToolAdmin: string | null
  currentConvId: string | null
  pendingProjectId: string | null
  pendingResourceId: string | null
  pendingCapabilityId: string | null
  pendingTaskId: string | null
  deepLinkConvId: string | null
  hasSavedLocation: boolean
}

const FT: Record<string, string> = {
  chat: '对话', board: '工作台', cap: '对话管理', res: '资源',
  lib: '个人空间', kb: '记忆管理', set: '设置', 'conversation-list': '会话列表', plugin: '插件页面', share: '只读分享', file: '只读文件',
}
// Ben 2026-11-09：顶部标题栏不重要，前台页头不再渲染大标题与说明；FRONT_TITLES 已移除。
const AT: Record<AdminView, string> = {
  authorization: '授权管理', ops: '运营数据', tenant: '租户与用户', host: '能力/插件治理', acap: '能力',
  ares: '资源', tooladmin: '工具后台', pub: '版本发布', devledger: 'Bug 台', cfg: '系统配置', memory: '记忆', 'fde-testing': 'FDE测试台', pluginadmin: 'FDE开发管理',
}

function projectActionMessage(key: string, params: Record<string, string> = {}, namespace: 'platform.shell' | 'platform.mobile' = 'platform.shell') {
  const messages = namespace === 'platform.shell' ? SHELL_BASE : MOBILE_BASE
  const displayParams = params.name === undefined ? params : { ...params, name: '\u2068' + params.name + '\u2069' }
  return { namespace, key, params: displayParams, fallback: messages[key] }
}

async function responseError(response: Response, fallback: string): Promise<string> {
  const body = await response.json().catch(() => null)
  return typeof body?.detail === 'string' ? body.detail : `${fallback}（${response.status}）`
}

// 手机用 coarse pointer + ≤1024px 自动启用；?mobile=1 仅用于窄屏桌面预览。
// ?mobile=0 优先强制桌面，localStorage dsh_mobile_off=1 保留为现有退出开关。
function useIsMobile() {
  const queryOverride = () => typeof window === 'undefined' ? null : mobileQueryOverride(window.location.search)
  const forceDesktop = () => {
    if (typeof window === 'undefined') return false
    try {
      if (queryOverride() === false) return true
      if (localStorage.getItem('dsh_mobile_off') === '1') return true
      if (queryOverride() === true) return false
    } catch { /* ignore */ }
    return false
  }
  const matches = () => {
    if (typeof window === 'undefined') return false
    if (forceDesktop()) return false
    if (queryOverride() === true) return true
    return window.matchMedia('(pointer: coarse)').matches && window.matchMedia('(max-width: 1024px)').matches
  }
  const [isMobile, setIsMobile] = useState(matches)
  useEffect(() => {
    const mqPointer = window.matchMedia('(pointer: coarse)')
    const mqWidth = window.matchMedia('(max-width: 1024px)')
    const handler = () => setIsMobile(matches())
    const onStorage = (event:StorageEvent) => {
      if(event.key===null||event.key==='dsh_mobile_off')handler()
    }
    mqPointer.addEventListener('change', handler)
    mqWidth.addEventListener('change', handler)
    window.addEventListener(MOBILE_LAYOUT_CHANGE_EVENT, handler)
    window.addEventListener('storage', onStorage)
    return () => {
      mqPointer.removeEventListener('change', handler)
      mqWidth.removeEventListener('change', handler)
      window.removeEventListener(MOBILE_LAYOUT_CHANGE_EVENT, handler)
      window.removeEventListener('storage', onStorage)
    }
  }, [])
  return isMobile
}

// Ben 2026-11-08：独立监听 CSS 的 760px 抽屉断点。窄屏走汉堡抽屉，折叠偏好不生效，
// 避免「折叠态内联 display:none」与 `show-nav` 冲突导致遮罩拦住整页、连汉堡都点不到（P0 锁死）。
function useIsNarrowDrawer() {
  const [narrow, setNarrow] = useState(() => typeof window !== 'undefined' && window.matchMedia('(max-width: 760px)').matches)
  useEffect(() => {
    const mq = window.matchMedia('(max-width: 760px)')
    const onChange = () => setNarrow(mq.matches)
    mq.addEventListener('change', onChange)
    return () => mq.removeEventListener('change', onChange)
  }, [])
  return narrow
}

// ---------- SVG 图标（lucide 风格，与原型一致） ----------
function Icon({ name, className = 'ic' }: { name: string; className?: string }) {
  const p: Record<string, React.ReactNode> = {
    shield: <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />,
    message: <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />,
    user: (<><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" /><circle cx="9" cy="7" r="4" /><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75" /></>),
    database: (<><ellipse cx="12" cy="5" rx="9" ry="3" /><path d="M3 5v14a9 3 0 0 0 18 0V5" /><path d="M3 12a9 3 0 0 0 18 0" /></>),
    folder: <path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2z" />,
    book: (<><path d="M9 18V5l12-2v13" /><circle cx="6" cy="18" r="3" /><circle cx="18" cy="16" r="3" /></>),
    calendar: (<><rect x="8" y="2" width="8" height="4" rx="1" /><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2" /><path d="M9 12h6M9 16h6" /></>),
    gear: (<><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" /></>),
    plus: <path d="M12 5v14M5 12h14" />,
    squarePen: (<><path d="M12 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7" /><path d="m16 3 5 5M10 14l1-4L19 2a2.12 2.12 0 0 1 3 3l-8 8Z" /></>),
    shieldPlus: (<><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z" /><path d="M12 8v8M8 12h8" /></>),
    back: (<><path d="m12 19-7-7 7-7" /><path d="M19 12H5" /></>),
    grid: (<><rect x="3" y="3" width="7" height="9" rx="1" /><rect x="14" y="3" width="7" height="5" rx="1" /><rect x="14" y="12" width="7" height="9" rx="1" /><rect x="3" y="16" width="7" height="5" rx="1" /></>),
    building: (<><path d="M3 21h18M5 21V7l8-4 6 3v15" /></>),
    box: (<><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z" /><path d="M3.27 6.96 12 12.01l8.73-5.05" /><path d="M12 22.08V12" /></>),
    send: <path d="m15 10 4.55-2.28A1 1 0 0 1 21 8.62V20a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V8.62a1 1 0 0 1 1.45-.9L9 10l3 4 3-4z" />,
    file: (<><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><path d="M14 2v6h6M16 13H8M16 17H8M10 9H8" /></>),
    sparkle: (<><path d="M9.5 2a2.5 2.5 0 0 1 2.5 2.5v5a2.5 2.5 0 0 1-5 0v-5A2.5 2.5 0 0 1 9.5 2z" /><path d="M6.5 22v-7.5a3 3 0 0 1 6 0V22M4 22h11" /></>),
    search: (<><circle cx="11" cy="11" r="8" /><path d="m21 21-4.3-4.3" /></>),
    sort: (<><path d="m3 16 4 4 4-4" /><path d="M7 20V4" /><path d="m21 8-4-4-4 4" /><path d="M17 4v16" /></>),
    archive: (<><rect x="2" y="3" width="20" height="5" rx="1" /><path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8" /><path d="M10 12h4" /></>),
    folderPlus: (<><path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2z" /><path d="M12 10v6M9 13h6" /></>),
    chevron: <path d="m9 18 6-6-6-6" />,
    clock: (<><circle cx="12" cy="12" r="10" /><path d="M12 6v6l4 2" /></>),
    edit: (<><path d="M12 20h9" /><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z" /></>),
    branch: (<><line x1="6" y1="3" x2="6" y2="15" /><circle cx="18" cy="6" r="3" /><circle cx="6" cy="18" r="3" /><path d="M18 9a9 9 0 0 1-9 9" /></>),
    moon: <path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z" />,
    sun: (<><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41" /></>),
    panelLeft: (<><rect x="3" y="3" width="18" height="18" rx="2" /><path d="M9 3v18" /></>),
    panelRight: (<><rect x="3" y="3" width="18" height="18" rx="2" /><path d="M15 3v18" /></>),
    more: (<><circle cx="12" cy="5" r="1" /><circle cx="12" cy="12" r="1" /><circle cx="12" cy="19" r="1" /></>),
    pin: (<><path d="M16 3 21 8l-3 1-4 4 1 4-2 2-3-5-6-6 2-2 4 1 4-4 2-3Z" /><path d="m4 20 5-5" /></>),
    share: (<><circle cx="18" cy="5" r="3" /><circle cx="6" cy="12" r="3" /><circle cx="18" cy="19" r="3" /><path d="m8.7 10.7 6.6-4.4M8.7 13.3l6.6 4.4" /></>),
    unread: (<><path d="M4 5h16v14H4z" /><path d="m4 6 8 6 8-6" /><circle cx="19" cy="18" r="3" /></>),
    brain: (<><path d="M12 5a3 3 0 1 0-5.997.125 4 4 0 0 0-2.526 5.77 4 4 0 0 0 .556 6.588A4 4 0 1 0 12 18Z" /><path d="M12 5a3 3 0 1 1 5.997.125 4 4 0 0 1 2.526 5.77 4 4 0 0 1-.556 6.588A4 4 0 1 1 12 18Z" /></>),
    sliders: (<><line x1="21" y1="4" x2="14" y2="4" /><line x1="10" y1="4" x2="3" y2="4" /><line x1="21" y1="12" x2="12" y2="12" /><line x1="8" y1="12" x2="3" y2="12" /><line x1="21" y1="20" x2="16" y2="20" /><line x1="12" y1="20" x2="3" y2="20" /><line x1="14" y1="2" x2="14" y2="6" /><line x1="8" y1="10" x2="8" y2="14" /><line x1="16" y1="18" x2="16" y2="22" /></>),
    trash: (<><path d="M3 6h18" /><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6" /><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" /></>),
    cpu: (<><rect x="4" y="4" width="16" height="16" rx="2" /><rect x="9" y="9" width="6" height="6" /><path d="M15 2v2M15 20v2M2 15h2M2 9h2M20 15h2M20 9h2M9 2v2M9 20v2" /></>),
    badge: (<><rect x="2" y="5" width="20" height="14" rx="2" /><circle cx="9" cy="11" r="2" /><path d="M6.17 15a3 3 0 0 1 5.66 0" /><path d="M16 10h2" /><path d="M16 14h2" /></>),
    target: (<><circle cx="12" cy="12" r="10" /><circle cx="12" cy="12" r="6" /><circle cx="12" cy="12" r="2" /></>),
    zap: <path d="M13 2 3 14h7l-1 8 10-12h-7l1-8z" />,
    mic: (<><rect x="9" y="2" width="6" height="12" rx="3" /><path d="M5 10v1a7 7 0 0 0 14 0v-1M12 18v4M8 22h8" /></>),
    layers: (<><path d="m12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z" /><path d="m22 12.38-9.17 4.16a2 2 0 0 1-1.66 0L2 12.38" /><path d="m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65" /></>),
  }
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
      {p[name] || null}
    </svg>
  )
}

function NavItem({ active, icon, label, onClick }: { active: boolean; icon: string | React.ReactNode; label: string; onClick: () => void }) {
  return (
    <div className={`nav-item${active ? ' active' : ''}`} role="button" tabIndex={0} aria-current={active ? 'page' : undefined} onClick={onClick} onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onClick() } }}>
      {typeof icon === 'string' ? <Icon name={icon} /> : icon}<span className="nav-label">{label}</span>
    </div>
  )
}

function NavigationEntryIcon({ entry }: { entry: VisibleNavigationEntry }) {
  const frontIcon = entry.side === 'front' ? ({ cap: 'message', 'conversation-list': 'message', lib: 'layers', board: 'grid' } as Record<string, string>)[entry.id] : undefined
  return (entry.source === 'builtin' || entry.source === 'platform') && entry.iconMode === 'original'
    ? <Icon name={frontIcon || entry.shell_icon || entry.icon} />
    : <AssetIcon name={entry.icon} variant="inline" />
}

function scopedPreferenceKey(side: NavigationSide, name: string): string {
  const account = getAccount()
  const owner = account?.id && account.tenant_id ? `${encodeURIComponent(account.tenant_id)}:${encodeURIComponent(account.id)}` : 'anonymous'
  return `dsh_shell_pref:${owner}:${side}:${name}`
}

function conversationRequestFor(token: string) {
  return (input: RequestInfo | URL, init?: RequestInit) => {
    const headers = new Headers(init?.headers)
    if (token) headers.set('Authorization', `Bearer ${token}`)
    return fetch(input, { ...init, headers })
  }
}

function ConfiguredNavigation({ side, entries, groups, activeId, onSelect }: {
  side: NavigationSide
  entries: VisibleNavigationEntry[]
  groups: { id: string; label: string; side: NavigationSide }[]
  activeId: string | null
  onSelect: (entry: VisibleNavigationEntry) => void
}) {
  const storageKey = scopedPreferenceKey(side, 'groups-collapsed')
  const [collapsedGroups, setCollapsedGroups] = useState<Set<string>>(() => {
    try { return new Set(JSON.parse(localStorage.getItem(storageKey) || '[]') as string[]) } catch { return new Set() }
  })
  const toggle = (id: string) => setCollapsedGroups(previous => {
    const next = new Set(previous)
    if (next.has(id)) next.delete(id); else next.add(id)
    try { localStorage.setItem(storageKey, JSON.stringify([...next])) } catch { /* best effort */ }
    return next
  })
  if(side==='front')return <>{entries.filter(entry=>entry.placement==='sidebar'&&entry.id!=='chat').map(entry=><NavItem key={entry.id} active={activeId===entry.id} icon={<NavigationEntryIcon entry={entry}/>} label={entry.label} onClick={()=>onSelect(entry)}/>)}</>
  const rendered = groups.flatMap(group => {
    const rows = entries.filter(entry => entry.placement === 'sidebar' && entry.group === group.id)
    if (!rows.length) return []
    const closed = collapsedGroups.has(group.id)
    return [<div key={`group:${group.id}`} className="nav-group nav-group-toggle" role="button" tabIndex={0} aria-expanded={!closed} onClick={() => toggle(group.id)} onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); toggle(group.id) } }}>
      <span>{group.label}</span><Icon name="chevron" className={`g-chevron${closed ? '' : ' open'}`} />
    </div>, ...(closed ? [] : rows.map(entry => <NavItem key={entry.id} active={activeId === entry.id} icon={<NavigationEntryIcon entry={entry} />} label={entry.label} onClick={() => onSelect(entry)} />))]
  })
  const ungrouped = entries.filter(entry => entry.placement === 'sidebar' && !groups.some(group => group.id === entry.group))
  return <>{rendered}{ungrouped.map(entry => <NavItem key={entry.id} active={activeId === entry.id} icon={<NavigationEntryIcon entry={entry} />} label={entry.label} onClick={() => onSelect(entry)} />)}</>
}

// ---------- 入口（登录 → 选择前台/后台，整合为一个正式卡片） ----------
// 快捷登录明文账号已移除（生产安全）：登录页不暴露任何账号密码，用户手工输入用户名/密码。

function formatExpiryForDisplay(value: string | null | undefined): string | null {
  if (!value) return null
  const timestamp = new Date(value).getTime()
  return Number.isFinite(timestamp) ? localizationHost.client.formatDate(timestamp, { dateStyle: 'medium', timeStyle: 'short' }) : null
}

function newRecoveryRequestId(): string {
  if (typeof globalThis.crypto?.randomUUID === 'function') return globalThis.crypto.randomUUID()
  return `recovery-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 14)}`
}

const LOGIN_ERROR_KEYS: ReadonlyMap<string, keyof typeof ENTRY_BASE> = new Map([
  ['403:disabled', 'login.accountDisabled'],
  ['403:expired', 'login.authorizationExpired'],
  ['503:temporarily_unavailable', 'login.temporarilyUnavailable'],
])

function Entry({ onEnter, account, onLogin, onLogout, showAdmin = true, loginGeneration }: { onEnter: (m: Mode) => void; account: AuthAccount | null; onLogin: (a: AuthAccount) => void | Promise<void>; onLogout: () => void; showAdmin?: boolean; loginGeneration: React.MutableRefObject<number> }) {
  const entry=useEntryMessages()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [keepLogin, setKeepLogin] = useState(true)
  const [loginError, setLoginError] = useState<{ message: string; status?: number; code?: string } | null>(null)
  const loginErrorKey = loginError?.status === 401
    ? 'login.invalidCredentials'
    : loginError && LOGIN_ERROR_KEYS.get(`${loginError.status}:${loginError.code}`)
  const [busy, setBusy] = useState(false)
  const [challenge, setChallenge] = useState<import('./login-submit').LoginChallenge | null>(null)
  const [answer, setAnswer] = useState('')
  const [retryUntil, setRetryUntil] = useState(0)
  const [retrySeconds, setRetrySeconds] = useState(0)
  useEffect(() => {
    if (!retryUntil) { setRetrySeconds(0); return }
    const tick = () => {
      const seconds = Math.max(0, Math.ceil((retryUntil - Date.now()) / 1000))
      setRetrySeconds(seconds)
      if (!seconds) setRetryUntil(0)
    }
    tick()
    const timer = window.setInterval(tick, 250)
    return () => window.clearInterval(timer)
  }, [retryUntil])
  const [recoveryOpen, setRecoveryOpen] = useState(false)
  const [recoveryValues, setRecoveryValues] = useState({ username: '', tenantCode: '', note: '', requestId: newRecoveryRequestId() })
  const [recoveryBusy, setRecoveryBusy] = useState(false)
  const [recoveryFeedback, setRecoveryFeedback] = useState<{ kind: 'success' | 'error'; key: string } | null>(null)
  const isMobile = useIsMobile()
  const isAdmin = showAdmin && canAccessAdmin() && !isMobile // 由权限和有效导航共同决定
  const authorizationExpiry = formatExpiryForDisplay(account?.authorization_expires_at)
  const sessionExpiry = formatExpiryForDisplay(account?.session_expires_at)

  // 清单第 2 项：登录提交抽出为可测实现，绑定 authGeneration 代次。
  // 退出/卸载时 logout 会递增该 ref，旧响应在 setAuth 前被丢弃；
  // 单次进行中保护覆盖按钮与 Enter 重复提交。实现按需加载，不占首屏入口。
  const loginSubmitterRef = useRef<ReturnType<typeof import('./login-submit').bindLoginSubmitter> | null>(null)
  const doLogin = async (u: string, p: string, keepLoginSelection: boolean) => {
    setLoginError(null); setBusy(true)
    try {
      if (!loginSubmitterRef.current) {
        const { bindLoginSubmitter } = await import('./login-submit')
        loginSubmitterRef.current = bindLoginSubmitter({
          getGeneration: () => loginGeneration.current,
          setAuth: (token, acct) => setAuth(token, acct as AuthAccount),
          onLogin, isMobile, onEnter, onError: (message, status, code) => setLoginError({ message, status, code }), onBusy: setBusy,
          onPrompt: prompt => {
            setLoginError({ message: prompt.message }); setChallenge(prompt.challenge); setAnswer('')
            setRetryUntil(prompt.retryAfter ? Date.now() + prompt.retryAfter * 1000 : 0)
          },
        })
      }
      return await loginSubmitterRef.current(u, p, keepLoginSelection,
        challenge ? { challenge_id: challenge.id, challenge_answer: answer } : undefined)
    } finally { setBusy(false) }
  }

  const submit = () => {
    if (busy || retryUntil > Date.now()) return
    if (challenge && !/^\d{5}$/.test(answer)) { setLoginError({ message: entry('login.challengeIncomplete') }); return }
    void doLogin(username, password, keepLogin)
  }
  const updateRecoveryValue = (key: 'username' | 'tenantCode' | 'note', value: string) => {
    setRecoveryValues(current => ({ ...current, [key]: value, requestId: newRecoveryRequestId() }))
    setRecoveryFeedback(null)
  }
  const submitRecovery = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (recoveryBusy) return
    const accountName = recoveryValues.username.trim()
    if (!accountName) {
      setRecoveryFeedback({ kind: 'error', key: 'recovery.required' })
      return
    }
    const payload = {
      username: accountName,
      ...(recoveryValues.tenantCode.trim() ? { tenant_code: recoveryValues.tenantCode.trim() } : {}),
      note: recoveryValues.note.trim(),
      request_id: recoveryValues.requestId,
    }
    setRecoveryBusy(true)
    setRecoveryFeedback(null)
    try {
      const response = await fetch('/api/v1/auth/recovery/request', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
      })
      const result = await response.json().catch(() => ({})) as { ok?: boolean; accepted?: boolean }
      if (response.status === 202 && result.ok === true && result.accepted === true) {
        setRecoveryFeedback({ kind: 'success', key: 'recovery.accepted' })
      } else if (response.status === 409) {
        setRecoveryValues(current => ({ ...current, requestId: newRecoveryRequestId() }))
        setRecoveryFeedback({ kind: 'error', key: 'recovery.conflict' })
      } else if (response.status === 422) {
        setRecoveryFeedback({ kind: 'error', key: 'recovery.invalid' })
      } else if (response.status === 429) {
        setRecoveryFeedback({ kind: 'error', key: 'recovery.rateLimit' })
      } else {
        setRecoveryFeedback({ kind: 'error', key: 'recovery.unavailable' })
      }
    } catch {
      setRecoveryFeedback({ kind: 'error', key: 'recovery.connection' })
    } finally {
      setRecoveryBusy(false)
    }
  }

  return (
    <div className="entry ui-entry">
      <div className="entry-shell entry-split">
        <div className="entry-brand-panel">
          <BrandLogo variant="horizontal" height={30} />
          <div className="muted brand-position entry-brand-position" style={{ fontSize: 12, marginTop: 10 }}>{entry('brand.position')}</div>
          <div className="entry-story">
            <div className="entry-kicker">{entry('brand.kicker')}</div>
            <h1>{entry('brand.titleOne')}<br /><span>{entry('brand.titleTwo')}</span></h1>
            <p>{entry('brand.descriptionOne')}<br />{entry('brand.descriptionTwo')}</p>
            <div className="entry-pillars"><span><Icon name="message" />{entry('brand.chat')}</span><span><Icon name="box" />{entry('brand.reuse')}</span><span><Icon name="shield" />{entry('brand.audit')}</span></div>
          </div>
          <div className="entry-art" aria-hidden="true"><svg viewBox="0 0 590 320" fill="none"><defs><linearGradient id="entry-paperfill" x1="100" y1="0" x2="500" y2="260" gradientUnits="userSpaceOnUse"><stop stopColor="#ffffff" stopOpacity=".65"/><stop offset="1" stopColor="#eef2ff" stopOpacity=".12"/></linearGradient></defs><path d="m90 164 219-125 219 125-219 126L90 164Z" stroke="#9db9e5" strokeOpacity=".4"/><path d="m40 193 270-156 270 156-270 155L40 193Z" stroke="#b2c4e9" strokeOpacity=".4"/><path d="m172 144 145-83 143 83-143 83-145-83Z" fill="url(#entry-paperfill)" stroke="#fff" strokeOpacity=".8"/><path d="m172 131 145-83 143 83-143 83-145-83Z" fill="url(#entry-paperfill)" stroke="#fff" strokeOpacity=".85"/><path d="m172 118 145-83 143 83-143 83-145-83Z" fill="url(#entry-paperfill)" stroke="#fff"/><path d="m258 105 68-39m-42 54 68-39m-42 54 45-26" stroke="#92ace1" strokeWidth="3" strokeLinecap="round"/><circle cx="462" cy="199" r="5" fill="#8aa9df"/><circle cx="156" cy="101" r="3" fill="#a6b4e2"/></svg></div>
          <div className="entry-brand-foot">{entry('brand.foot')}</div>
        </div>
        <div className="entry-form-panel">
          <div className="entry-mobile-brand"><BrandLogo height={26} /><div className="muted brand-position" style={{ fontSize: 12, marginTop: 10 }}>{entry('brand.position')}</div></div>
          {account ? (
            <div className="entry-stage">
              <div className="login-who">{entry('account.signedIn')}<b><bdi>{account.name}</bdi></b>（<bdi>{account.username}</bdi>）</div>
              {authorizationExpiry && <div className="entry-authorization-expiry">{entry('account.authorizationUntil')}<bdi>{authorizationExpiry}</bdi></div>}
              {sessionExpiry && <div className="entry-authorization-expiry">{entry('account.sessionUntil')}<bdi>{sessionExpiry}</bdi></div>}
              <div className="entry-cards">
                <div className="entry-card" onClick={() => onEnter('front')}>
                  <div className="t"><div className="ic-box blue"><Icon name="message" /></div><h2>{entry('front.title')}</h2></div>
                  <p>{entry('front.description')}</p>
                </div>
                {isAdmin && (
                  <div className="entry-card" onClick={() => onEnter('admin')}>
                    <div className="t"><div className="ic-box violet"><Icon name="sliders" /></div><h2>{entry('admin.title')}</h2></div>
                    <p>{entry('admin.description')}</p>
                  </div>
                )}
              </div>
              <button className="entry-logout" onClick={onLogout}>{entry('action.logout')}</button>
            </div>
          ) : (
            <div className="entry-stage">
              <AnonymousLocaleChoice/>
              <div className="entry-form-heading"><div>{entry('login.welcome')}</div><h2>{entry('login.title')}</h2><p>{entry('login.hint')}</p></div>
              <div className="login-box">
                <label className="login-field">
                  <span>{entry('login.username')}</span>
                  <input dir="auto" placeholder={entry('login.usernamePlaceholder')} value={username} disabled={busy} onChange={(e) => {
                    setUsername(e.target.value); setChallenge(null); setAnswer(''); setRetryUntil(0); setLoginError(null)
                  }} autoFocus />
                </label>
                <label className="login-field">
                  <span>{entry('login.password')}</span>
                  <input dir="auto" type="password" placeholder={entry('login.passwordPlaceholder')} value={password} onChange={(e) => setPassword(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') submit() }} />
                </label>
                {challenge && <div className="login-field">
                  <label htmlFor="login-verification">{entry('login.verificationCode')}</label>
                  <img src={challenge.image} width="180" height="52" alt={entry('login.challengeImage')} />
                  <audio src={challenge.audio} controls preload="none" aria-label={entry('login.challengeAudio')} style={{ maxWidth: '100%' }} />
                  <input id="login-verification" autoComplete="off" inputMode="numeric" maxLength={5} value={answer}
                    onChange={e => setAnswer(e.target.value.replace(/\D/g, ''))} onKeyDown={e => { if (e.key === 'Enter') submit() }} />
                </div>}
                {loginError && <div className="login-err" role="alert">{loginErrorKey ? entry(loginErrorKey) : loginError.message}</div>}
                <button className="btn primary login-btn" onClick={submit} disabled={busy || retrySeconds > 0}>{busy ? entry('login.busy') : retrySeconds ? entry('login.retrySeconds', {seconds: retrySeconds}) : entry('login.submit')}</button>
                <div className="login-assistance">
                  <div className="login-session-choice">
                    <label className="login-keep-session">
                      <input type="checkbox" checked={keepLogin} onChange={event => setKeepLogin(event.target.checked)} />
                      <span>{entry('login.keep')}</span>
                    </label>
                  </div>
                  <button type="button" className="entry-text-button" aria-expanded={recoveryOpen} aria-controls="entry-recovery-request" onClick={() => { setRecoveryFeedback(null); setRecoveryOpen(value => !value) }}>{entry('login.forgot')}</button>
                </div>
                {recoveryOpen && <form id="entry-recovery-request" className="recovery-request-dialog entry-recovery-request" onSubmit={submitRecovery}>
                  <div><h3>{entry('recovery.title')}</h3></div>
                  <label>{entry('recovery.account')}
                    <input dir="auto" required autoComplete="username" maxLength={128} value={recoveryValues.username} onChange={event => updateRecoveryValue('username', event.target.value)} placeholder={entry('recovery.accountPlaceholder')} />
                  </label>
                  <label>{entry('recovery.organization')}
                    <input dir="auto" maxLength={128} value={recoveryValues.tenantCode} onChange={event => updateRecoveryValue('tenantCode', event.target.value)} placeholder={entry('recovery.organizationPlaceholder')} />
                  </label>
                  <label>{entry('recovery.note')}
                    <textarea dir="auto" maxLength={2000} value={recoveryValues.note} onChange={event => updateRecoveryValue('note', event.target.value)} placeholder={entry('recovery.notePlaceholder')} />
                  </label>
                  {recoveryFeedback && <div className={recoveryFeedback.kind === 'error' ? 'login-err' : 'recovery-request-result'} role={recoveryFeedback.kind === 'error' ? 'alert' : 'status'}>{entry(recoveryFeedback.key)}</div>}
                  <div className="recovery-request-actions">
                    <button className="btn" type="button" onClick={() => setRecoveryOpen(false)}>{entry('action.close')}</button>
                    <button className="btn primary" type="submit" disabled={recoveryBusy || !recoveryValues.username.trim()}>{recoveryBusy ? entry('recovery.submitting') : entry('recovery.submit')}</button>
                  </div>
                </form>}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

// 统一底部展示；认证、权限与各入口处理沿用 App 现有状态。
function SidebarFooter({ mode, account, dataProduct, themeError, onBack, onSettings, onSwitch, bottomEntries = [], bottomConfig, footerLayout = 'compact', onNavigation }: {
  mode?: 'front' | 'admin'
  account: AuthAccount | null
  themeError: string
  onBack: () => void
  onSettings: () => void
  onSwitch?: (mode: 'front' | 'admin') => void
  bottomEntries?: VisibleNavigationEntry[]
  bottomConfig?: Record<string, unknown>
  dataProduct?: RemoteApplication | null
  footerLayout?: 'compact' | 'twoRows'
  onNavigation?: (entry: VisibleNavigationEntry) => void
}) {
  const shell=useShellMessages()
  const name = account?.name || account?.username || shell('user.fallback')
  const [more, setMore] = useState(false)
  const limit = [2, 3, 5, 8].includes(Number(bottomConfig?.limit)) ? Number(bottomConfig?.limit) : 5
  const size = [18, 20, 24].includes(Number(bottomConfig?.size)) ? Number(bottomConfig?.size) : 20
  const visibleEntries = bottomEntries.slice(0, limit)
  const overflow = bottomEntries.slice(limit)
  return <div className="sidebar-footer">
    {visibleEntries.length > 0 && <div className="sidebar-plugin-tray" style={{ '--tray-icon-size': `${size}px`, '--tray-rows': Number(bottomConfig?.rows) === 2 ? 2 : 1 } as React.CSSProperties}>
      {visibleEntries.map(entry => <button key={entry.id} type="button" className="sidebar-plugin-icon" title={entry.label} aria-label={entry.label} onClick={() => onNavigation?.(entry)}><NavigationEntryIcon entry={entry} /></button>)}
      {overflow.length > 0 && <button type="button" className="sidebar-plugin-icon" title={shell('nav.morePages')} aria-expanded={more} onClick={() => setMore(value => !value)}><Icon name="more" /></button>}
      {more && overflow.length > 0 && <div className="sidebar-plugin-overflow">{overflow.map(entry => <button type="button" key={entry.id} onClick={() => { setMore(false); onNavigation?.(entry) }}><NavigationEntryIcon entry={entry} /><span>{entry.label}</span></button>)}</div>}
    </div>}
    {mode === 'admin' && onSwitch && <nav className="admin-footer-destinations" aria-label={shell('nav.platformEntries')}>
      <button type="button" onClick={() => onSwitch('front')} title={shell('nav.front')} aria-label={shell('nav.front')}><Icon name="back" /><span>{shell('nav.front')}</span></button>
      <RemoteApplicationLink application={FDE_PLATFORM} translate={shell} />
      {dataProduct && <RemoteApplicationLink application={dataProduct} translate={shell} />}
    </nav>}
    {themeError && <div role="alert" style={{ color: 'var(--danger)', fontSize: 12, padding: '4px 8px' }}>{themeError}</div>}
    <div className={`side-user${footerLayout === 'twoRows' ? ' twoRows' : ''}`}>
      <button className="side-account" onClick={onBack} title={shell('nav.back')} aria-label={shell('nav.backForUser',{name})}>
        <span className="n" title={name}>{name}</span>
      </button>
      {/* 明暗切换已移入「个人设置 → 主题外观」（Ben 2026-11-08），侧栏不再保留月亮按钮。 */}
      <button className="set-gear" onClick={onSettings} title={shell('nav.settings')} aria-label={shell('nav.settings')}><Icon name="gear" /></button>
    </div>
  </div>
}

// ---------- 前台侧栏 ----------
interface Conv { id: string; name: string; status: string; latest_run_status?: string | null; background_activity?: 'running' | 'cleanup_pending' | null; archived?: boolean; pinned?: boolean; project?: string | null; updated_at?: string; created_at?: string; unread?: boolean; turn_busy?: boolean; professional_profile?: ProfessionalDialogueBinding | null }
interface Project { id: string; name: string; description: string; created_at: string; professional_profiles?: Array<{profile_id: string; provider: string; marker?: string; is_default?: boolean}> }

function ProjectCreateDialog({onClose, onCreate}: {onClose: () => void; onCreate: (name: string, description: string) => void | Promise<void>}) {
  const text=useShellMessages()
  const [name,setName]=useState(''), [description,setDescription]=useState(''), [busy,setBusy]=useState(false), [error,setError]=useState<string|null>(null)
  const submitting=useRef(false)
  const submit=async (event: React.FormEvent) => {
    event.preventDefault()
    if(submitting.current || !name.trim()) return
    submitting.current=true; setBusy(true); setError(null)
    try { await onCreate(name.trim(),description.trim()); onClose() }
    catch(e) { setError(e instanceof Error && e.message ? e.message : '') }
    finally { submitting.current=false; setBusy(false) }
  }
  return <div className="modal" onClick={()=>{if(!busy)onClose()}}>
    <form className="modal-box" role="dialog" aria-modal="true" aria-label={text('chat.createProject')} style={{width:380,maxWidth:'calc(100vw - 32px)'}} onClick={e=>e.stopPropagation()} onSubmit={submit}>
      <h3>{text('chat.createProject')}</h3>
      <label>{text('chat.projectName')}<input value={name} disabled={busy} onChange={e=>setName(e.target.value)} autoFocus required /></label>
      <label>{text('chat.projectDescription')}<textarea className="cfg-textarea" style={{minHeight:60,resize:'vertical'}} value={description} disabled={busy} onChange={e=>setDescription(e.target.value)} /></label>
      {error !== null && <p role="alert">{error || text('chat.createFailed')}</p>}
      <div className="btns"><button type="button" className="btn" disabled={busy} onClick={onClose}>{text('chat.cancel')}</button><button type="submit" className="btn primary" disabled={busy||!name.trim()}>{text(busy?'chat.creating':'chat.create')}</button></div>
    </form>
  </div>
}

function resetConversationTitleOverflow(root: ParentNode) {
  root.querySelectorAll<HTMLElement>('.hi-name-overflowing').forEach(title => {
    title.classList.remove('hi-name-overflowing')
    title.style.removeProperty('--chat-title-scroll-distance')
    title.style.removeProperty('--chat-title-scroll-duration')
  })
}

function measureConversationTitleOverflow(root: HTMLElement) {
  const speedValue = Number.parseFloat(getComputedStyle(root).getPropertyValue('--chat-hover-speed'))
  const speed = Number.isFinite(speedValue) && speedValue > 0 ? speedValue : 28
  root.querySelectorAll<HTMLElement>('.front-recent-list .hi-name, .front-project-list .hi-name').forEach(title => {
    const list = title.closest<HTMLElement>('.front-recent-list, .front-project-list')
    const text = title.querySelector<HTMLElement>('.hi-name-text')
    const distance = text ? text.scrollWidth - title.clientWidth : 0
    const enabled = Boolean(list?.classList.contains('hover-scroll') && !root.classList.contains('collapsed') && !title.classList.contains('hi-name-hidden'))
    if (enabled && text && distance > 2) {
      title.classList.add('hi-name-overflowing')
      title.style.setProperty('--chat-title-scroll-distance', String(distance) + 'px')
      title.style.setProperty('--chat-title-scroll-duration', String(Math.max(2, distance / speed)) + 's')
    } else {
      title.classList.remove('hi-name-overflowing')
      title.style.removeProperty('--chat-title-scroll-distance')
      title.style.removeProperty('--chat-title-scroll-duration')
    }
  })
}

function syncConversationTitleResizeObservations(
  root: ParentNode,
  observer: Pick<ResizeObserver, 'observe' | 'unobserve'>,
  observed: Set<HTMLElement>,
) {
  const current = new Set(root.querySelectorAll<HTMLElement>('.hi-name, .hi-name-text'))
  observed.forEach(node => {
    if (current.has(node)) return
    observer.unobserve(node)
    observed.delete(node)
  })
  current.forEach(node => {
    if (observed.has(node)) return
    observer.observe(node)
    observed.add(node)
  })
}

function FrontSidebar({ view, footer, conversations, currentId, pendingProjectId, onSelect, onNewInProject, onRename, onFork, onArchive, onDelete, onMoveProject, projects, professionalProfiles, onNewProfessional, onCreateProject, onRenameProject, onDeleteProject, onPurgeProject, onPin, onUnread, onShare, theme, menuEntries, menuGroups, activeMenuId, onMenuSelect, workspaceModes = [], activeWorkspaceModeId, workspaceHidden = false, chatConfig = {}, navConfig = {}, toggleRequest = 0, onCollapsedChange }: {
  view: FrontView; footer: React.ReactNode
  conversations: Conv[]; currentId: string | null; pendingProjectId: string | null
  onSelect: (id: string) => void; onNew: () => void
  onNewInProject: (projectId: string | null) => void
  onRename: (id: string) => void; onFork: (id: string) => void
  onArchive: (id: string, archived: boolean) => void
  onMoveProject: (id: string, project: string | null) => void
  projects: Project[]
  professionalProfiles: ProfessionalDialogueProfile[]
  onNewProfessional: (profileId: string, projectId: string) => Promise<void>
  onCreateProject: (name: string, description: string) => void | Promise<void>
  onDelete: (id: string) => void
  onRenameProject: (id: string) => void; onDeleteProject: (id: string) => void
  onPurgeProject: (id: string) => void; onPin: (id: string, pinned: boolean) => void; onUnread: (id: string) => void; onShare: (id: string) => void
  theme: 'light' | 'dark'
  menuEntries: VisibleNavigationEntry[]; menuGroups: NavigationGroup[]; activeMenuId: string | null; onMenuSelect: (entry: VisibleNavigationEntry) => void
  workspaceModes?: ReturnType<typeof workspaceModeEntries>; activeWorkspaceModeId?: string; workspaceHidden?: boolean
  chatConfig?: Record<string, unknown>; navConfig?: Record<string, unknown>
  // Ben 2026-11-08: 折叠状态由侧栏自持并写入偏好；外层只镜像用于渲染「展开侧栏」入口，
  // 可用 toggleRequest 自增信号请求切换折叠态，不覆盖 initialCollapsed 等配置初始值。
  toggleRequest?: number
  onCollapsedChange?: (collapsed: boolean) => void
}) {
  const text = useShellMessages()
  const shared = useMobileMessages()
  const entryText = useEntryMessages()
  const locale = localizationHost.client.getLocale().effective_locale
  const relativeFormatter = useMemo(() => new Intl.RelativeTimeFormat(locale, {numeric: 'auto'}), [locale])
  const professionalCreateBusy = useRef(false)
  const dialog = useDialog()
  const [professionalCreating, setProfessionalCreating] = useState(false)
  const createProfessional = async (profileId: string, projectId: string) => {
    if (professionalCreateBusy.current) throw new Error('正在新建专业对话，请稍候。')
    professionalCreateBusy.current = true
    setProfessionalCreating(true)
    try { await onNewProfessional(profileId, projectId) }
    finally { professionalCreateBusy.current = false; setProfessionalCreating(false) }
  }
  const titleHoverRootRef = useRef<HTMLElement | null>(null)
  const [query, setQuery] = useState('')
  const shortcuts = useConversationShortcuts(scopedPreferenceKey('front', 'conversation-shortcuts'))
  const projectSortKey=scopedPreferenceKey('front','project-sort')
  const readProjectSort=(): {recent:boolean;order:string[]} | null => {
    try { const data=JSON.parse(localStorage.getItem(projectSortKey)||'null'); return data && typeof data.recent==='boolean' && Array.isArray(data.order) ? {recent:data.recent,order:data.order.filter((id:unknown):id is string=>typeof id==='string')} : null } catch {return null}
  }
  const [projectSort,setProjectSort]=useState(()=>({key:projectSortKey,value:readProjectSort()}))
  const savedProjectSort=projectSort.key===projectSortKey?projectSort.value:readProjectSort()
  const [sortError,setSortError]=useState('')
  const [sortAsc, setSortAsc] = useState(savedProjectSort?.recent ?? chatConfig.sortRecent !== false) // true = 最近更新（默认），false = 手动排序
  const sortTouched = useRef(false)
  useEffect(() => { if (!sortTouched.current) setSortAsc(savedProjectSort?.recent ?? chatConfig.sortRecent !== false) }, [chatConfig.sortRecent, projectSortKey])
  const manualProjects=savedProjectSort?.order ?? projects.map(p=>p.id)
  const saveProjectSort=(recent:boolean,order=manualProjects) => {
    const value={recent,order}
    sortTouched.current=true;setSortAsc(recent);setSortError('')
    try {localStorage.setItem(projectSortKey,JSON.stringify(value));setProjectSort({key:projectSortKey,value})}
    catch {setSortError('排序暂时无法保存，刷新后可能丢失。');setProjectSort({key:projectSortKey,value})}
  }
  const moveProject=(id:string,offset:number) => {
    const order=[...manualProjects.filter(id=>projects.some(p=>p.id===id)),...projects.map(p=>p.id).filter(id=>!manualProjects.includes(id))]
    const at=order.indexOf(id),to=at+offset
    if(at<0||to<0||to>=order.length)return
    ;[order[at],order[to]]=[order[to],order[at]]
    saveProjectSort(false,order)
  }
  useEffect(()=>{
    sortTouched.current=false
    setSortAsc(readProjectSort()?.recent ?? chatConfig.sortRecent !== false)
    setSortError('')
  },[projectSortKey])
  const [sortMenu, setSortMenu] = useState<{ x: number; y: number } | null>(null)
  const [menu, setMenu] = useState<{ kind: 'conversation' | 'project' | 'move'; id: string; x: number; y: number; returnFocus: HTMLElement | null } | null>(null)
  const [moveMenu, setMoveMenu] = useState<{ id: string; x: number; y: number; returnFocus: HTMLElement | null } | null>(null)
  const touchTimer = useRef<number | null>(null)
  const suppressTouchClick = useRef(false)
  const [projectModal, setProjectModal] = useState(false)
  const expandedProjectsKey = scopedPreferenceKey('front', 'expanded-projects')
  const [expanded, setExpanded] = useState<Set<string>>(() => {
    try { return new Set(JSON.parse(localStorage.getItem(expandedProjectsKey) || '[]') as string[]) } catch { return new Set() }
  })
  const [expandedProjectChats, setExpandedProjectChats] = useState<Set<string>>(new Set())
  useEffect(() => {
    try { localStorage.setItem(expandedProjectsKey, JSON.stringify([...expanded])) } catch { /* ignore */ }
  }, [expanded, expandedProjectsKey])
  const [showArchived, setShowArchived] = useState(false)
  const collapsedKey = scopedPreferenceKey('front', 'collapsed')
  const widthKey = scopedPreferenceKey('front', 'width')
  const allowCollapse = navConfig.allowCollapse !== false
  const collapsedWidth = typeof navConfig.collapsedWidth === 'number' && Number.isFinite(navConfig.collapsedWidth) ? Math.max(64, Math.min(120, navConfig.collapsedWidth)) : 56
  const [collapsedStateRaw, setCollapsedState] = useState(() => {
    try { const stored = localStorage.getItem(collapsedKey); return allowCollapse && (stored === null ? chatConfig.initialCollapsed === true : stored === '1') } catch { return allowCollapse && chatConfig.initialCollapsed === true }
  })
  const collapseTouched = useRef(false)
  // Ben 2026-11-08：窄屏（≤760px）走汉堡抽屉，折叠偏好不生效。
  // 否则「折叠态内联 display:none」会与 `show-nav`（只改 left）冲突，
  // 造成遮罩拦住整页、侧栏不出现、连汉堡都点不到（P0 导航锁死）。
  const narrowDrawer = useIsNarrowDrawer()
  // 有效折叠态：窄屏强制展开；raw 保留用户意图用于跨窄屏/桌面持久化。
  const collapsed = collapsedStateRaw && !narrowDrawer
  const handledToggleRequest = useRef(toggleRequest)
  const setCollapsed = (next: boolean) => {
    collapseTouched.current = true
    setCollapsedState(allowCollapse && next)
  }
  // 折叠偏好：以 raw（用户意图）为准写显式值；窄屏不覆盖、同帧偶数次点击也落盘，
  // 避免刷新被 initialCollapsed 拉回、与用户刚看到的展开态不一致（P2）。
  useEffect(() => {
    try { localStorage.setItem(collapsedKey, collapsedStateRaw ? '1' : '0') } catch { /* best effort */ }
  }, [collapsedStateRaw, collapsedKey])
  useEffect(() => {
    const pending = toggleRequest - handledToggleRequest.current
    if (pending <= 0) return
    handledToggleRequest.current = toggleRequest
    // 按信号次数结算（含同一帧内多次触发），函数式更新避免闭包持有旧值，保证连点奇偶一致。
    collapseTouched.current = true
    setCollapsedState(current => allowCollapse && (pending % 2 === 1 ? !current : current))
  }, [toggleRequest, allowCollapse])
  useEffect(() => {
    if (collapseTouched.current || !allowCollapse) return
    try { if (localStorage.getItem(collapsedKey) === null) setCollapsedState(chatConfig.initialCollapsed === true) } catch { /* Storage unavailable: keep the current shell state. */ }
  }, [allowCollapse, chatConfig.initialCollapsed, collapsedKey])
  useEffect(() => { if (!allowCollapse && collapsedStateRaw) setCollapsedState(false) }, [allowCollapse, collapsedStateRaw])
  // Ben 2026-11-08: 有效折叠态同步给外层，供页头渲染「收起/展开侧栏」入口。
  useEffect(() => { onCollapsedChange?.(collapsed) }, [collapsed, onCollapsedChange])
  const configuredWidth = typeof chatConfig.width === 'number' && Number.isFinite(chatConfig.width)
    ? Math.max(180, Math.min(560, chatConfig.width))
    : typeof navConfig.width === 'number' && Number.isFinite(navConfig.width) ? Math.max(180, Math.min(560, navConfig.width)) : 270
  const widthPreferencePresent = useRef<boolean | null>(null)
  if (widthPreferencePresent.current === null) { try { widthPreferencePresent.current = localStorage.getItem(widthKey) !== null } catch { widthPreferencePresent.current = false } }
  const [sidebarWidth, setSidebarWidth] = useState(() => {
    try { const stored = Number(localStorage.getItem(widthKey)); return Number.isFinite(stored) && stored >= 180 && stored <= 560 ? stored : configuredWidth } catch { return configuredWidth }
  })
  useEffect(() => {
    if (!widthPreferencePresent.current) return
    try { localStorage.setItem(widthKey, String(sidebarWidth)) } catch { /* ignore */ }
  }, [sidebarWidth, widthKey])
  useEffect(() => {
    if (!widthPreferencePresent.current) setSidebarWidth(configuredWidth)
  }, [configuredWidth])
  const onResizeStart = (e: React.MouseEvent) => {
    e.preventDefault()
    const startX = e.clientX
    const startW = sidebarWidth
    const onMove = (ev: MouseEvent) => {
      const w = Math.max(180, Math.min(560, startW + ev.clientX - startX))
      widthPreferencePresent.current = true
      setSidebarWidth(w)
    }
    const onUp = () => { document.removeEventListener('mousemove', onMove); document.removeEventListener('mouseup', onUp) }
    document.addEventListener('mousemove', onMove)
    document.addEventListener('mouseup', onUp)
  }
  const [searchOpen, setSearchOpen] = useState(false)
  const cancelSearch = () => { setSearchOpen(false); setQuery('') }
  const [projectsCollapsed, setProjectsCollapsed] = useState(false) // 会话项目折叠
  const [recentExpanded, setRecentExpanded] = useState(false)
  const [projectsExpanded, setProjectsExpanded] = useState(false)
  const [manualOrder, setManualOrder] = useState<string[]>([])
  const [dropTarget, setDropTarget] = useState<{ id: string; pos: 'before' | 'after' } | null>(null)

  useEffect(() => {
    const root = titleHoverRootRef.current
    if (!root) return
    let frame = 0
    const scheduleMeasure = () => {
      if (frame) return
      frame = window.requestAnimationFrame(() => {
        frame = 0
        if (root.isConnected) measureConversationTitleOverflow(root)
      })
    }
    const resizeObserver = new ResizeObserver(scheduleMeasure)
    const observedTitleNodes = new Set<HTMLElement>()
    const observeTitleNodes = () => syncConversationTitleResizeObservations(root, resizeObserver, observedTitleNodes)
    observeTitleNodes()
    const mutationObserver = new MutationObserver(records => {
      const relevant = records.some(record => {
        if (record.type !== 'attributes' || !(record.target instanceof HTMLElement)) return true
        if (record.target.matches('.hi-name')) {
          if (record.attributeName !== 'class') return false
          const wasHidden = (record.oldValue || '').split(/\s+/).includes('hi-name-hidden')
          return wasHidden !== record.target.classList.contains('hi-name-hidden')
        }
        return true
      })
      if (!relevant) return
      observeTitleNodes()
      scheduleMeasure()
    })
    mutationObserver.observe(root, { subtree: true, childList: true, characterData: true, attributes: true, attributeOldValue: true, attributeFilter: ['class', 'style'] })
    scheduleMeasure()
    return () => {
      mutationObserver.disconnect()
      resizeObserver.disconnect()
      observedTitleNodes.clear()
      if (frame) window.cancelAnimationFrame(frame)
      resetConversationTitleOverflow(root)
    }
  }, [])

  useEffect(() => {
    const close = () => { setMenu(null); setMoveMenu(null); setSortMenu(null) }
    document.addEventListener('click', close)
    return () => document.removeEventListener('click', close)
  }, [])
  useEffect(() => () => { if (touchTimer.current !== null) window.clearTimeout(touchTimer.current) }, [])

  const openContextMenu = (kind: 'conversation' | 'project' | 'move', id: string, x: number, y: number, returnFocus: HTMLElement | null) => {
    setMoveMenu(null)
    setMenu({ kind, id, x, y, returnFocus })
  }
  const startTouchMenu = (kind: 'conversation' | 'project', id: string, event: React.TouchEvent<HTMLElement>) => {
    if (touchTimer.current !== null) window.clearTimeout(touchTimer.current)
    const target = event.currentTarget
    const touch = event.touches[0]
    touchTimer.current = window.setTimeout(() => {
      suppressTouchClick.current = true
      openContextMenu(kind, id, touch.clientX, touch.clientY, target)
    }, 550)
  }
  const endTouchMenu = () => {
    if (touchTimer.current !== null) window.clearTimeout(touchTimer.current)
    touchTimer.current = null
  }

  useEffect(() => {
    setManualOrder((prev) => {
      const cur = conversations.map((c) => c.id)
      const prevSet = new Set(prev)
      const ordered = prev.filter((id) => cur.includes(id))
      const added = cur.filter((id) => !prevSet.has(id))
      return [...ordered, ...added]
    })
  }, [conversations])

  const reorder = (srcId: string, targetId: string, pos: 'before' | 'after') => {
    setManualOrder((prev) => {
      const arr = prev.filter((id) => id !== srcId)
      const idx = arr.indexOf(targetId)
      if (idx === -1) return prev
      arr.splice(pos === 'before' ? idx : idx + 1, 0, srcId)
      return arr
    })
  }
  const sortByOrder = (arr: Conv[]) => {
    // 最近更新：按 updated_at 降序（发完消息自动上移）
    if (sortAsc) return [...arr].sort((a, b) => String(b.updated_at || '').localeCompare(String(a.updated_at || '')))
    // 手动排序：拖拽顺序
    const idx = new Map(manualOrder.map((id, i) => [id, i]))
    return [...arr].sort((a, b) => (idx.get(a.id) ?? 0) - (idx.get(b.id) ?? 0))
  }

  const searchTerm = query.trim().toLocaleLowerCase()
  const matches = (c: Conv) => !searchTerm || c.name.toLocaleLowerCase().includes(searchTerm)
  const searchResults = searchTerm ? conversations.filter(matches) : []
  // A conversation filed into a section lives ONLY in that section: it must not
  // also appear under 会话项目 / 最近会话 (Ben 2026-11-08). Sections are a local
  // navigation grouping, so the exclusion is computed here from the same hook.
  const sectionedIds = new Set(shortcuts.sections.flatMap(section => section.conversations))
  const active = conversations.filter((c) => !c.archived && !sectionedIds.has(c.id))
  const archived = conversations.filter((c) => c.archived && matches(c))
  const inProject = (pid: string) => active.filter((c) => c.project === pid && matches(c))
  const relTime = (value?: string) => {
    if (!value) return ''
    const timestamp = Date.parse(value)
    if (!Number.isFinite(timestamp)) return ''
    const minutes = Math.floor((Date.now() - timestamp) / 60000)
    if (minutes < 1) return relativeFormatter.format(0, 'second')
    if (minutes < 60) return relativeFormatter.format(-minutes, 'minute')
    const hours = Math.floor(minutes / 60)
    if (hours < 24) return relativeFormatter.format(-hours, 'hour')
    const days = Math.floor(hours / 24)
    if (days < 7) return relativeFormatter.format(-days, 'day')
    const weeks = Math.floor(days / 7)
    if (weeks < 5) return relativeFormatter.format(-weeks, 'week')
    const months = Math.floor(days / 30)
    if (months < 12) return relativeFormatter.format(-months, 'month')
    return relativeFormatter.format(-Math.floor(days / 365), 'year')
  }
  const renderItem = (c: Conv, indent = false, shortcut = false) => (
    <div
      key={c.id}
      className={`hist-item${chatConfig.unreadState !== false && c.unread ? ' is-unread' : ''}${currentId === c.id ? ' active' : ''}${indent ? ' indented' : ''}${!shortcut && dropTarget?.id === c.id ? ` drop-${dropTarget.pos}` : ''}`}
      data-unread={c.unread ? 'true' : 'false'} role="button" tabIndex={0} aria-haspopup="menu" aria-current={currentId === c.id ? 'page' : undefined}
      draggable={!collapsed && !c.turn_busy}
      onDragStart={(e) => { if (c.turn_busy) { e.preventDefault(); return } e.dataTransfer.setData('text/plain', c.id) }}
      onDragEnd={() => setDropTarget(null)}
      onDragOver={shortcut ? undefined : (e) => { e.preventDefault(); const rect = (e.currentTarget as HTMLElement).getBoundingClientRect(); setDropTarget({ id: c.id, pos: e.clientY < rect.top + rect.height / 2 ? 'before' : 'after' }) }}
      onDrop={shortcut ? undefined : (e) => { e.preventDefault(); const src = e.dataTransfer.getData('text/plain'); const rect = (e.currentTarget as HTMLElement).getBoundingClientRect(); if (src && src !== c.id) reorder(src, c.id, e.clientY < rect.top + rect.height / 2 ? 'before' : 'after') }}
      onContextMenu={event => { event.preventDefault(); openContextMenu('conversation', c.id, event.clientX, event.clientY, event.currentTarget) }}
      onKeyDown={event => { if (isContextActionKey(event.nativeEvent)) { event.preventDefault(); openContextMenu('conversation', c.id, event.currentTarget.getBoundingClientRect().left, event.currentTarget.getBoundingClientRect().bottom, event.currentTarget) } else if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); if (suppressTouchClick.current) { suppressTouchClick.current = false; return } onSelect(c.id) } }}
      onTouchStart={event => startTouchMenu('conversation', c.id, event)} onTouchEnd={endTouchMenu} onTouchMove={endTouchMenu} onTouchCancel={endTouchMenu}
      onClick={() => { if (suppressTouchClick.current) { suppressTouchClick.current = false; return } onSelect(c.id) }}
    >
      {c.pinned && chatConfig.pinnedMark !== false
        ? <button type="button" className="hi-pinned" title={shared('unpin')} aria-label={shared('unpin')} style={{ width: 16, justifyContent: 'center' }}
            onClick={event => { event.stopPropagation(); onPin(c.id, false) }}><Icon name="pin" /></button>
        : <span aria-hidden="true" style={{ display: 'inline-block', width: 16, flex: 'none' }} />}
      <span className={`hi-name${chatConfig.titles === false ? ' hi-name-hidden' : ''}`} title={chatConfig.titles === false ? undefined : c.name} aria-label={c.name} style={{ WebkitLineClamp: numeric('lines', 1) }}><span className="hi-name-text">{chatConfig.titles === false ? '\u00a0' : c.name}</span></span>
      <ConversationStatusIndicator conversation={c} showRunning={chatConfig.thinkingState !== false}/>
      <span className="hi-actions" aria-label={chatConfig.unreadState !== false && c.unread ? text('chat.unreadUpdate') : ''}>
        {chatConfig.unreadState !== false && c.unread ? <span className="sr-only">{text('chat.unreadUpdate')}</span> : null}
        <button className="hi-icon" title={c.turn_busy ? shared('busy') : text('chat.moreActions')} disabled={c.turn_busy} onClick={(e) => { e.stopPropagation(); setMenu({ kind: 'conversation', id: c.id, x: e.clientX, y: e.clientY, returnFocus: e.currentTarget }) }}><Icon name="more" className="ic" /></button>
      </span>
      {chatConfig.time !== false && <span className="hi-time" style={{ marginLeft: 'auto' }}>{relTime(c.updated_at || c.created_at)}</span>}
    </div>
  )


  const convById = (id: string) => conversations.find((x) => x.id === id)
  // 当前位置高亮：项目不再随「打开会话」高亮（避免与「会话」「工作台」叠加多个蓝色）；
  // 仅「新建会话已选项目」瞬时高亮该项目；「未分组」按当前会话是否未分组高亮。
  const activeProject = view === 'chat' && currentId === null ? pendingProjectId : null
  const focusProject = conversations.find(row => row.id === currentId)?.project || pendingProjectId
  useEffect(() => {
    const project = focusProject
    if (!project) return
    setExpanded(previous => previous.has(project) ? previous : new Set([...previous, project]))
    setProjectsCollapsed(false)
    setProjectsExpanded(true)
    setExpandedProjectChats(previous => previous.has(project) ? previous : new Set([...previous, project]))
  }, [currentId, focusProject])
  const canShow = (name: string, fallback = true) => typeof chatConfig[name] === 'boolean' ? chatConfig[name] as boolean : fallback
  const numeric = (name: string, fallback: number) => typeof chatConfig[name] === 'number' && Number.isFinite(chatConfig[name]) ? chatConfig[name] as number : fallback
  const numericNav = (name: string, fallback: number) => typeof navConfig[name] === 'number' && Number.isFinite(navConfig[name]) ? navConfig[name] as number : fallback
  const navStyle = {
    '--nav-pad-x': `${numericNav('padX', 9)}px`, '--nav-pad-y': `${numericNav('padY', 0)}px`,
    '--nav-row-x': `${numericNav('rowX', 6)}px`, '--nav-row-y': `${numericNav('rowY', 7)}px`,
    '--nav-row-gap': `${numericNav('rowGap', 2)}px`, '--nav-group-gap': `${numericNav('groupGap', 16)}px`,
    '--nav-icon-gap': `${numericNav('iconGap', 7)}px`, '--nav-header-x': `${numericNav('headerX', 12)}px`,
    '--nav-header-y': `${numericNav('headerY', 17)}px`, '--nav-footer-x': `${numericNav('footerX', 10)}px`, '--nav-footer-y': `${numericNav('footerY', 10)}px`,
    '--chat-title-font-size': `${Math.max(12, Math.min(18, numeric('fontSize', 13)))}px`,
    '--chat-secondary-font-size': `${Math.max(12, Math.min(18, numeric('fontSize', 13)) - 1)}px`,
    '--chat-row-height': `${numeric('rowHeight', 34)}px`, '--chat-text-left': `${numeric('textLeft', 6)}px`, '--chat-indent': `${numeric('indent', 16)}px`,
    '--chat-lines': numeric('lines', 1), '--chat-hover-speed': `${numeric('hoverSpeed', 28)}px`,
  } as React.CSSProperties
  const projectUpdated=(p:Project)=>Math.max(Date.parse(p.created_at)||0,...conversations.filter(c=>c.project===p.id).map(c=>Date.parse(c.updated_at||c.created_at||'')||0))
  const projectOrder=new Map(manualProjects.map((id:string,index:number)=>[id,index]))
  const orderedProjectsAll = projects.filter(project => !query || project.name.includes(query) || inProject(project.id).length > 0).sort((a,b)=>sortAsc
    ? projectUpdated(b)-projectUpdated(a)||a.id.localeCompare(b.id)
    : (projectOrder.get(a.id)??Number.MAX_SAFE_INTEGER)-(projectOrder.get(b.id)??Number.MAX_SAFE_INTEGER))
  const projectLimit = Math.max(1, numeric('projectLimit', 3))
  const projectChatLimit = Math.max(1, numeric('projectChatLimit', 2))
  const recentLimit = Math.max(1, numeric('recentLimit', 3))
  const orderedProjects = canShow('more') && !projectsExpanded ? orderedProjectsAll.slice(0, projectLimit) : orderedProjectsAll
  // Section membership wins over 置顶 / 项目 / 最近: a filed conversation shows
  // only inside its section (the pin mark is still visible in that row).
  const pinnedRows = sortByOrder(active.filter(c => c.pinned && matches(c)))
  const legacyRows = sortByOrder(active.filter(c => !c.project && matches(c)))
  const recentRows = sortByOrder(active.filter(c => !c.pinned && matches(c)))
  const visibleRecentRows = canShow('more') && !recentExpanded ? recentRows.slice(0, recentLimit) : recentRows
  const moduleDefaults = ['new', 'search', 'projects', 'recent', 'archive']
  const moduleOrder = Array.isArray(chatConfig.moduleOrder) && chatConfig.moduleOrder.length === moduleDefaults.length
    && new Set(chatConfig.moduleOrder).size === moduleDefaults.length
    && chatConfig.moduleOrder.every(value => moduleDefaults.includes(String(value)))
    ? chatConfig.moduleOrder.map(String)
    : moduleDefaults
  const projectLabel = navigationChatLabel(chatConfig, 'projectLabel', text('chat.projects'), {preferLocalDefault:true})
  const recentLabel = navigationChatLabel(chatConfig, 'recentLabel', text('chat.recent'), {preferLocalDefault:true})
  const contextActionConfig = chatConfig.context_actions && typeof chatConfig.context_actions === 'object' ? chatConfig.context_actions as Record<string, unknown> : {}
  const configuredActionKeys = (side: 'conversation' | 'project', fallback: string[]) => {
    const config = contextActionConfig[side] && typeof contextActionConfig[side] === 'object' ? contextActionConfig[side] as Record<string, unknown> : {}
    const allowed = new Set(fallback)
    const requested = Array.isArray(config.order) ? config.order.filter((key): key is string => typeof key === 'string' && allowed.has(key)) : []
    const enabled = Array.isArray(config.enabled) ? new Set(config.enabled.filter((key): key is string => typeof key === 'string' && allowed.has(key))) : new Set(fallback)
    return [...new Set([...requested, ...fallback])].filter(key => enabled.has(key))
  }
  const conversationContextItems = (id: string): ContextActionItem[] => {
    const conversation = convById(id)
    if (!conversation) return []
    const byId: Record<string, ContextActionItem> = {
      pin: { id: 'pin', label: shared(conversation.pinned ? 'unpin' : 'pin'), icon: <Icon name="pin" />, onSelect: () => onPin(id, !conversation.pinned) },
      rename: { id: 'rename', label: shared('renameChat'), icon: <Icon name="edit" />, onSelect: () => onRename(id) },
      share: { id: 'share', label: shared('share'), icon: <Icon name="share" />, onSelect: () => onShare(id) },
      unread: { id: 'unread', label: shared('markUnread'), icon: <Icon name="unread" />, onSelect: () => onUnread(id) },
      fork: { id: 'fork', label: shared('fork'), icon: <Icon name="branch" />, onSelect: () => onFork(id) },
      move: { id: 'move', label: text('chat.moveProject'), icon: <Icon name="folder" />, onSelect: () => menu && setMoveMenu({ id, x: menu.x, y: menu.y, returnFocus: menu.returnFocus }) },
      archive: { id: 'archive', label: shared(conversation.archived ? 'unarchive' : 'archive'), icon: <Icon name="archive" />, onSelect: () => onArchive(id, !conversation.archived) },
      delete: { id: 'delete', label: shared('deleteChat'), icon: <Icon name="trash" />, danger: true, disabled: conversation.turn_busy || conversation.status === 'thinking', onSelect: () => onDelete(id) },
    }
    const actions = configuredActionKeys('conversation', ['pin', 'rename', 'share', 'unread', 'fork', 'move', 'archive', 'delete', 'purge'])
      .filter(key => byId[key])
      .map(key => byId[key])
    // One collapsible "分区" entry instead of N flat "添加到分区 · …" rows (Ben 2026-11-08).
    // Placed directly below 重命名; other items keep their original ids, order and onSelect handlers.
    const sectionItem: ContextActionItem = {
      id: 'sections', label: text('chat.shortcutSections'), icon: <Icon name="layers" />,
      onSelect: () => {},
      submenu: () => {
        const rows: ContextActionItem[] = shortcuts.sections.map((section): ContextActionItem => ({
          id: `section:${section.id}`, label: section.name, icon: <Icon name="layers" />,
          checked: section.conversations.includes(id),
          onSelect: () => { if (section.conversations.includes(id)) shortcuts.remove(section.id, id); else shortcuts.add(section.id, id) },
        }))
        const joined = shortcuts.sections.filter(section => section.conversations.includes(id))
        // Explicit way back out of a section: the row itself has no × button any more
        // (Ben 2026-11-08), so removal lives here where it is discoverable.
        const leaves = joined.map((section): ContextActionItem => ({
          id: `section-out:${section.id}`, label: text('chat.shortcutRemoveFrom', {name: section.name}), icon: <Icon name="back" />,
          separated: true, action: true,
          onSelect: () => shortcuts.remove(section.id, id),
        }))
        return [
          ...rows,
          ...leaves,
          {
            id: 'section:new', label: text('chat.shortcutNewAction'), icon: <Icon name="plus" />, separated: true, action: true,
            onSelect: () => {
              void dialog.prompt({ title: () => text('chat.shortcutNew'), message: () => text('chat.shortcutDescription') }).then(name => {
                if (name?.trim()) void shortcuts.createSection(name.trim(), id)
              })
            },
          } satisfies ContextActionItem,
        ]
      },
    }
    // Keep 分区 directly below 重命名. When a tenant config hides/reorders
    // rename, fall back to just below 置顶 (its default neighbour) instead of
    // appending to the end, so the entry never drifts away from the top. (D7)
    const renameIndex = actions.findIndex(item => item.id === 'rename')
    const pinIndex = actions.findIndex(item => item.id === 'pin')
    const anchor = renameIndex >= 0 ? renameIndex : pinIndex >= 0 ? pinIndex : -1
    return anchor >= 0
      ? [...actions.slice(0, anchor + 1), sectionItem, ...actions.slice(anchor + 1)]
      : [sectionItem, ...actions]
  }
  const projectContextItems = (id: string): ContextActionItem[] => {
    const project = projects.find(item => item.id === id)
    if (!project) return []
    const allExpanded = projects.length > 0 && projects.every(item => expanded.has(item.id))
    const byId: Record<string, ContextActionItem> = {
      expand: { id: 'expand', label: text(expanded.has(id) ? 'project.collapse' : 'project.expand'), icon: <Icon name="chevron" />, onSelect: () => setExpanded(current => { const next = new Set(current); if (next.has(id)) next.delete(id); else next.add(id); return next }) },
      new: { id: 'new', label: text('chat.newInProject'), icon: <Icon name="plus" />, onSelect: () => {
        setMenu(null)
        onNewInProject(id)
      } },
      rename: { id: 'rename', label: shared('renameProject'), icon: <Icon name="edit" />, onSelect: () => onRenameProject(id) },
      all: { id: 'all', label: text(allExpanded ? 'project.collapseAll' : 'project.expandAll'), icon: <Icon name="more" />, onSelect: () => setExpanded(allExpanded ? new Set() : new Set(projects.map(item => item.id))) },
      delete: { id: 'delete', label: text('project.remove'), icon: <Icon name="archive" />, danger: true, onSelect: () => onDeleteProject(id) },
      purge: { id: 'purge', label: text('project.purge'), icon: <Icon name="trash" />, danger: true, onSelect: () => onPurgeProject(id) },
    }
    return configuredActionKeys('project', ['expand', 'new', 'rename', 'all', 'delete', 'purge'])
      .filter(key => byId[key])
      .map(key => byId[key])
  }
  const moveContextItems = (id: string): ContextActionItem[] => [
    ...projects.filter(project => project.id !== convById(id)?.project).map(project => ({ id: `project:${project.id}`, label: project.name, icon: <Icon name="folder" />, onSelect: () => onMoveProject(id, project.id) })),
  ]
  const toggleProject = (id: string) => setExpanded(previous => {
    const next = new Set(previous)
    if (next.has(id)) next.delete(id); else next.add(id)
    return next
  })
  const renderProjectRow = (project: Project) => {
    const items = sortByOrder(inProject(project.id))
    const isOpen = canShow('projectOpen') && expanded.has(project.id)
    const expandedChildren = expandedProjectChats.has(project.id) || !canShow('more')
    const children = expandedChildren ? items : items.slice(0, projectChatLimit)
    const toggleChildren = () => setExpandedProjectChats(previous => {
      const next = new Set(previous)
      if (next.has(project.id)) next.delete(project.id); else next.add(project.id)
      return next
    })
    return <div key={project.id} className="project-tree-item">
      <div className={`nav-item project-item${project.id === activeProject ? ' active' : ''}`} role="button" tabIndex={canShow('projectOpen') ? 0 : -1} aria-expanded={isOpen} aria-haspopup="menu"
        onClick={() => { if (suppressTouchClick.current) { suppressTouchClick.current = false; return }; if (canShow('projectOpen')) toggleProject(project.id) }}
        onContextMenu={event => { event.preventDefault(); openContextMenu('project', project.id, event.clientX, event.clientY, event.currentTarget) }}
        onKeyDown={event => { if (isContextActionKey(event.nativeEvent)) { event.preventDefault(); const rect = event.currentTarget.getBoundingClientRect(); openContextMenu('project', project.id, rect.left, rect.bottom, event.currentTarget) } else if (canShow('projectOpen') && (event.key === 'Enter' || event.key === ' ')) { event.preventDefault(); toggleProject(project.id) } }}
        onTouchStart={event => startTouchMenu('project', project.id, event)} onTouchEnd={endTouchMenu} onTouchMove={endTouchMenu} onTouchCancel={endTouchMenu}
        onDragOver={event => event.preventDefault()} onDrop={event => { event.preventDefault(); const source = event.dataTransfer.getData('text/plain'); if (source) onMoveProject(source, project.id) }}>
        <Icon name="chevron" className={`ic chevron${isOpen ? ' open' : ''}`} /><Icon name="folder" className="ic" />
        <span className="nav-label" title={project.name} style={{ WebkitLineClamp: numeric('lines', 1) }}>{project.name}</span>
        {canShow('counts') && <span className="proj-count">{items.length}</span>}
        {!sortAsc && <span className="project-order-controls" onKeyDown={e=>e.stopPropagation()}>
          <button type="button" aria-label={text('project.moveUp', {name: project.name})} disabled={orderedProjectsAll[0]?.id===project.id} onClick={e=>{e.stopPropagation();moveProject(project.id,-1)}}>↑</button>
          <button type="button" aria-label={text('project.moveDown', {name: project.name})} disabled={orderedProjectsAll[orderedProjectsAll.length-1]?.id===project.id} onClick={e=>{e.stopPropagation();moveProject(project.id,1)}}>↓</button>
        </span>}
        <button type="button" className="project-new-chat" title={text('chat.newInProject')} aria-label={shared('newInProject', {name: project.name})}
          onKeyDown={event => event.stopPropagation()}
          onClick={event => {
            event.stopPropagation()
            onNewInProject(project.id)
          }}><Icon name="plus" className="ic" /></button>
      </div>
      {isOpen && canShow('nested') && children.map(conversation => renderItem(conversation, true))}
      {isOpen && canShow('nested') && canShow('more') && items.length > projectChatLimit && <button type="button" className="nav-show-more" onClick={toggleChildren}>{text(expandedChildren ? 'project.fewerConversations' : 'project.moreConversations')}</button>}
    </div>
  }
  const moduleRenderers: Record<string, () => React.ReactNode> = {
    new: () => canShow('showNew') && (!collapsed || navConfig.collapsedNew !== false)
      ? <div className={`new-chat-entry${professionalProfiles.length ? ' has-professional' : ''}`}>
        <button type="button" className="new-chat" aria-label={text('chat.new')} title={text('chat.new')} onClick={() => onNewInProject(pendingProjectId || conversations.find(item=>item.id===currentId)?.project || null)}>
          <Icon name="squarePen" className="ic" />{!collapsed && <span>{canShow('newText') ? text('chat.new') : ''}</span>}
        </button>
        {professionalProfiles.length > 0 && <fieldset className="professional-actions" disabled={professionalCreating} aria-busy={professionalCreating} aria-label={shared('professionalChat')}>
          <Suspense fallback={null}><ProfessionalConversationEntry
            profiles={professionalProfiles} projects={projects}
            currentProjectId={pendingProjectId || conversations.find(item => item.id === currentId)?.project}
            actionLabel={shared('professionalChat')} forceMenu icon={<Icon name="squarePen" />} collapsed={collapsed} onCreate={createProfessional} /></Suspense>
        </fieldset>}
      </div>
      : null,
    search: () => null,
    projects: () => !collapsed && canShow('projects') ? (searchOpen ? <div className="ws-searchpanel">
      <div className="ws-search-bar"><span className="box"><Icon name="search" className="ic" />
        <input placeholder={text('chat.searchTitles')} aria-label={text('chat.searchTitles')} autoFocus value={query}
          onChange={event => setQuery(event.target.value)} onKeyDown={event => { if (event.key === 'Escape') cancelSearch() }} />
      </span><button type="button" className="cancel" onClick={cancelSearch}>{text('chat.cancel')}</button></div>
      {searchTerm ? (searchResults.length ? searchResults.map(conversation => renderItem(conversation, false, true)) : <p className="empty">{text('chat.noMatch')}</p>) : <p className="empty">{text('chat.searchTitlesHint')}</p>}
    </div> : <>

      <div className="nav-group ws-group nav-group-toggle" role="button" tabIndex={0} aria-expanded={!projectsCollapsed}
        onClick={() => setProjectsCollapsed(value => !value)} onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); setProjectsCollapsed(value => !value) } }}>
        <span>{projectLabel}{canShow('counts') ? `（${orderedProjectsAll.length}）` : ''}</span><span className="ws-actions">
          <button type="button" className="ws-search-toggle" title={text('chat.search')} aria-label={text('chat.search')} onClick={event => { event.stopPropagation(); setSearchOpen(true) }}><Icon name="search" className="ic" /></button>
          {canShow('sortRecent') && <button type="button" title={text('chat.sort')} aria-label={text('chat.sort')} onClick={event => { event.stopPropagation(); setSortMenu(sortMenu ? null : { x: event.clientX, y: event.clientY }) }}><Icon name="sort" className="ic" /></button>}
          <button type="button" title={text('chat.addProject')} aria-label={text('chat.addProject')} onClick={event => { event.stopPropagation(); setProjectModal(true) }}><Icon name="folderPlus" className="ic" /></button>
          <Icon name="chevron" className={`g-chevron${projectsCollapsed ? '' : ' open'}`} />
        </span>
      </div>
      {!projectsCollapsed && <div className={`front-project-list${canShow('hoverScroll') ? ' hover-scroll' : ''}`} style={numeric('height', 0) > 0 ? { maxHeight: `${numeric('height', 0)}px`, overflowY: 'auto' } : undefined}>
        {sortError && <p role="alert">{sortError}</p>}{orderedProjects.map(renderProjectRow)}
        {orderedProjectsAll.length === 0 && canShow('emptyProjects') && <div className="muted" style={{ padding: '4px 10px', fontSize: 12 }}>{text('chat.noProjects')}</div>}
        {canShow('more') && orderedProjectsAll.length > projectLimit && <button type="button" className="nav-show-more" onClick={() => setProjectsExpanded(value => !value)}>{text(projectsExpanded ? 'chat.lessProjects' : 'chat.moreProjects')}</button>}
      </div>}
    </>) : null,
    recent: () => !collapsed && canShow('recent', false) ? <>
      <div className="nav-group nav-group-loc" style={{ padding: '10px 10px 3px' }}>{recentLabel}{canShow('counts') ? `（${recentRows.length}）` : ''}</div>
      <div className={`front-recent-list${canShow('hoverScroll') ? ' hover-scroll' : ''}`} style={numeric('recentHeight', 0) > 0 ? { maxHeight: `${numeric('recentHeight', 0)}px`, overflowY: 'auto' } : undefined}>
        {visibleRecentRows.map(conversation => renderItem(conversation))}
        {recentRows.length === 0 && active.length === 0 && canShow('emptyProjects') && <div className="muted" style={{ padding: '4px 10px', fontSize: 12 }}>{text('chat.noConversations')}</div>}
        {canShow('more') && recentRows.length > recentLimit && <button type="button" className="nav-show-more" onClick={() => setRecentExpanded(value => !value)}>{recentExpanded ? '收起会话' : '更多会话'}</button>}
      </div>
    </> : null,
    archive: () => !collapsed && canShow('archive', false) && archived.length > 0 ? <>
      <div className="nav-group archived-toggle" role="button" tabIndex={0} aria-expanded={showArchived} onClick={() => setShowArchived(value => !value)} onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); setShowArchived(value => !value) } }}>
        <span>{canShow('counts') ? text('chat.archiveCount', {n: archived.length}) : text('chat.archiveGroup')}</span><span>{showArchived ? '▾' : '▸'}</span>
      </div>
      {showArchived && sortByOrder(archived).map(conversation => renderItem(conversation))}
    </> : null,
  }
  const renderedChatModules = moduleOrder.filter(module => !['search','new','archive'].includes(module)).map(module => <Fragment key={module}>{moduleRenderers[module]?.()}</Fragment>)
  const frontSidebarEntries = menuEntries.filter(entry => entry.placement === 'sidebar' && !['chat','board','lib','conversation-list','cap','res'].includes(entry.id) && !entry.workspace_mode)
  const renderNavigation = (entries: VisibleNavigationEntry[]) => entries.length > 0 && (!collapsed || navConfig.collapsedMenus !== false)
    ? <ConfiguredNavigation side="front" entries={entries} groups={menuGroups} activeId={activeMenuId} onSelect={onMenuSelect} />
    : null

  // Ben 2026-11-08：折叠后沿批准原型整条上下文侧栏不显示（对应原型 .collapsed .side{display:none}），
  // 展开入口留在主内容区。保留组件挂载以维持折叠状态与偏好同步，不用卸载导致展开后又被偏好重置。
  const sidebarHidden = workspaceHidden || collapsed

  return (
    <aside ref={titleHoverRootRef} {...(sidebarHidden ? {inert:''} : {})} aria-hidden={sidebarHidden || undefined} className={`sidebar ui-sidebar${collapsed ? ' collapsed' : ''}`} style={{ ...navStyle, display:sidebarHidden?'none':undefined, width: collapsed ? collapsedWidth : sidebarWidth, '--collapsed-nav-width': `${collapsedWidth}px` } as React.CSSProperties}>
      {!collapsed && <div className="sidebar-resize-handle" onMouseDown={onResizeStart} />}
      <div className="brand brand-lockup">
        <div className="logo" onClick={collapsed ? () => { collapseTouched.current = true; setCollapsed(false) } : () => onNewInProject(pendingProjectId || conversations.find(item=>item.id===currentId)?.project || null)} title={collapsed ? text('nav.sidebarExpand') : text('chat.new')}><BrandLogo variant={collapsed ? 'icon' : 'horizontal'} height={26} surface={theme === 'dark' ? 'plate' : 'plain'} /></div>
        {collapsed && <div className="expand-overlay" onClick={() => { collapseTouched.current = true; setCollapsed(false) }} title={text('nav.sidebarExpand')} role="button" tabIndex={0} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); collapseTouched.current = true; setCollapsed(false) } }}><Icon name="panelRight" className="ic" /></div>}
        {!collapsed && <div className="muted brand-position sidebar-brand-position">{entryText('brand.position')}</div>}
      </div>
      <nav className="nav sidebar-nav-configured" style={navStyle}>
        {workspaceModes.some(mode => mode.kind !== 'conversation' && mode.entry.id !== activeWorkspaceModeId) && <div className="workspace-mode-switch" role="group" aria-label={text('nav.workspaceModes')}>
          {workspaceModes.filter(mode => mode.kind !== 'conversation' && mode.entry.id !== activeWorkspaceModeId).map(mode => <button key={mode.entry.id} className="btn sm" type="button" title={text('nav.switchWorkspace', {label: mode.label})} aria-label={text('nav.switchWorkspace', {label: mode.label})} onClick={() => onMenuSelect(mode.entry)}>
            <Icon name={mode.entry.icon} />{!collapsed && <span>{text('nav.switchWorkspace', {label: mode.label})}</span>}
          </button>)}
        </div>}
        {moduleRenderers.search()}
        {moduleRenderers.new()}
        {renderNavigation(frontSidebarEntries)}
        <div className="front-chat-sections">
          {!collapsed && pinnedRows.length > 0 && <section className="front-pinned-list" aria-label={shared('pinnedChats')}>
            {pinnedRows.map(conversation => renderItem(conversation))}
          </section>}
          {!collapsed && <ConversationShortcutSections shortcuts={shortcuts} conversationIds={conversations.filter(c => !c.archived).map(item => item.id)} renderConversation={id => { const conversation = convById(id); return conversation ? renderItem(conversation, false, true) : null }}/>} 
          {renderedChatModules}
          {!collapsed && !canShow('recent', false) && legacyRows.length > 0 && <section aria-label={shared('legacyChats')}>
            <details><summary className="nav-group ws-group">{text('chat.historyUngrouped')}</summary>
            {legacyRows.map(conversation => renderItem(conversation))}</details>
          </section>}
        </div>
      </nav>
      {sortMenu && (
        <div className="conv-menu" style={{ left: sortMenu.x, top: sortMenu.y }} onClick={(e) => e.stopPropagation()}
          ref={(el) => { if (el) { const first = el.querySelector('div') as HTMLElement; first?.focus() } }}
          onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); setSortMenu(null) } }}
          role="menu" tabIndex={-1}>
          <div role="menuitemradio" aria-checked={!sortAsc} tabIndex={0} onClick={()=>{saveProjectSort(false);setSortMenu(null)}} onKeyDown={e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();saveProjectSort(false);setSortMenu(null)}}}>{!sortAsc?'✓ ':''}手工排序</div>
          <div role="menuitemradio" aria-checked={sortAsc} tabIndex={0} onClick={()=>{saveProjectSort(true);setSortMenu(null)}} onKeyDown={e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();saveProjectSort(true);setSortMenu(null)}}}>{sortAsc?'✓ ':''}最近更新</div>
        </div>
      )}
      {menu && <ContextActionMenu x={menu.x} y={menu.y} items={menu.kind === 'project' ? projectContextItems(menu.id) : conversationContextItems(menu.id)} returnFocus={menu.returnFocus} onClose={() => setMenu(null)} />}
      {moveMenu && <ContextActionMenu x={moveMenu.x} y={moveMenu.y} items={moveContextItems(moveMenu.id)} returnFocus={moveMenu.returnFocus} onClose={() => setMoveMenu(null)} />}
      {projectModal && <ProjectCreateDialog onClose={()=>setProjectModal(false)} onCreate={onCreateProject} />}
      {footer}
    </aside>
  )
}

// ---------- 后台侧栏 ----------
function AdminSidebar({ footer, entries, groups, activeId, onSelect, navConfig = {} }: {
  footer: React.ReactNode
  entries: VisibleNavigationEntry[]; groups: NavigationGroup[]; activeId: string | null
  onSelect: (entry: VisibleNavigationEntry) => void; navConfig?: Record<string, unknown>
}) {
  const entry = useEntryMessages()
  const shell = useShellMessages()
  const collapsedKey = scopedPreferenceKey('admin', 'collapsed')
  const widthKey = scopedPreferenceKey('admin', 'width')
  const allowCollapse = navConfig.allowCollapse !== false
  const collapsedWidth = typeof navConfig.collapsedWidth === 'number' && Number.isFinite(navConfig.collapsedWidth) ? Math.max(64, Math.min(120, navConfig.collapsedWidth)) : 80
  const configuredWidth = typeof navConfig.width === 'number' && Number.isFinite(navConfig.width) ? Math.max(180, Math.min(560, navConfig.width)) : 270
  const [collapsed, setCollapsed] = useState(() => {
    try { const stored = localStorage.getItem(collapsedKey); return allowCollapse && (stored === null ? navConfig.initialCollapsed === true : stored === '1') } catch { return allowCollapse && navConfig.initialCollapsed === true }
  })
  const collapseTouched = useRef(false)
  useEffect(() => { if (!collapseTouched.current) return; try { localStorage.setItem(collapsedKey, collapsed ? '1' : '0') } catch { /* best effort */ } }, [collapsed, collapsedKey])
  useEffect(() => {
    if (collapseTouched.current || !allowCollapse) return
    try { if (localStorage.getItem(collapsedKey) === null) setCollapsed(navConfig.initialCollapsed === true) } catch { /* Storage unavailable: keep the current shell state. */ }
  }, [allowCollapse, navConfig.initialCollapsed, collapsedKey])
  useEffect(() => { if (!allowCollapse && collapsed) setCollapsed(false) }, [allowCollapse, collapsed])
  const widthPreferencePresent = useRef<boolean | null>(null)
  if (widthPreferencePresent.current === null) { try { widthPreferencePresent.current = localStorage.getItem(widthKey) !== null } catch { widthPreferencePresent.current = false } }
  const [sidebarWidth, setSidebarWidth] = useState(() => {
    try { const stored = Number(localStorage.getItem(widthKey)); return Number.isFinite(stored) && stored >= 180 && stored <= 560 ? stored : configuredWidth } catch { return configuredWidth }
  })
  useEffect(() => { if (!widthPreferencePresent.current) return; try { localStorage.setItem(widthKey, String(sidebarWidth)) } catch { /* best effort */ } }, [sidebarWidth, widthKey])
  useEffect(() => { if (!widthPreferencePresent.current) setSidebarWidth(configuredWidth) }, [configuredWidth])
  const onResizeStart = (event: React.MouseEvent) => {
    event.preventDefault()
    const startX = event.clientX, startWidth = sidebarWidth
    const onMove = (move: MouseEvent) => { widthPreferencePresent.current = true; setSidebarWidth(Math.max(180, Math.min(560, startWidth + move.clientX - startX))) }
    const onUp = () => { document.removeEventListener('mousemove', onMove); document.removeEventListener('mouseup', onUp) }
    document.addEventListener('mousemove', onMove); document.addEventListener('mouseup', onUp)
  }
  const number = (name: string, fallback: number) => typeof navConfig[name] === 'number' && Number.isFinite(navConfig[name]) ? navConfig[name] as number : fallback
  const style = {
    '--nav-pad-x': `${number('padX', 9)}px`, '--nav-pad-y': `${number('padY', 0)}px`, '--nav-row-x': `${number('rowX', 6)}px`, '--nav-row-y': `${number('rowY', 8)}px`,
    '--nav-row-gap': `${number('rowGap', 2)}px`, '--nav-group-gap': `${number('groupGap', 16)}px`, '--nav-icon-gap': `${number('iconGap', 7)}px`,
    '--nav-header-x': `${number('headerX', 12)}px`, '--nav-header-y': `${number('headerY', 17)}px`, '--nav-footer-x': `${number('footerX', 10)}px`, '--nav-footer-y': `${number('footerY', 10)}px`,
  } as React.CSSProperties
  return <aside className={`sidebar ui-sidebar admin-sidebar${collapsed ? ' collapsed' : ''}`} style={{ ...style, width: collapsed ? collapsedWidth : sidebarWidth, '--collapsed-nav-width': `${collapsedWidth}px` } as React.CSSProperties}>
    {!collapsed && <div className="sidebar-resize-handle" onMouseDown={onResizeStart} />}
    <div className="brand">
      <div className="logo"><BrandLogo variant={collapsed ? 'icon' : 'horizontal'} height={22} /></div>
      {!collapsed && allowCollapse && <button className="fold-toggle" type="button" aria-label={shell('nav.adminCollapse')} onClick={() => { collapseTouched.current = true; setCollapsed(true) }}><Icon name="panelLeft" /></button>}
      {collapsed && <button className="admin-expand" type="button" aria-label={shell('nav.adminExpand')} onClick={() => { collapseTouched.current = true; setCollapsed(false) }}><Icon name="panelRight" /></button>}
      {!collapsed && <div className="muted brand-position sidebar-brand-position" style={{ fontSize: 12, fontWeight: 400, letterSpacing: 0 }}>{entry('admin.title')}</div>}
    </div>
    <nav className="nav sidebar-nav-configured" style={style}>
      {(!collapsed || navConfig.collapsedMenus !== false) && <ConfiguredNavigation side="admin" entries={entries.filter(entry => entry.placement === 'sidebar' && (!collapsed || entry.id !== 'chat'))} groups={groups} activeId={activeId} onSelect={onSelect} />}
    </nav>
    {footer}
  </aside>
}

// ---------- 占位视图（内容后续轮次填充） ----------
function Placeholder({ title, detail = '本视图内容将在后续轮次接入真实数据（对齐原型-v6）' }: { title: string; detail?: string }) {
  return (
    <section className="view">
      <div className="detail" style={{ display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <div className="placeholder">
          <Icon name="box" />
          <div style={{ fontWeight: 600, color: 'var(--ink-2)', marginBottom: 6 }}>{title}</div>
          <div className="muted">{detail}</div>
        </div>
      </div>
    </section>
  )
}

// ---------- 工作台（决定账 #29：用户自定义能力快捷入口） ----------
function MobilePublicHeaderSlots({ account }: { account: AuthAccount | null }) {
  const text = useMobileMessages()
  const { slots, error } = useWorkbenchSlots()
  const headerSlots = headerWorkbenchSlots(slots)
  if (!headerSlots.length) return <button className="mobile-nav-entry mobile-public-entry-unavailable" disabled title={error || text('unavailableEntry')}>
    <Icon name="workbench" /><span>{error || text('noPublicEntry')}</span>
  </button>
  return <>{headerSlots.map(slot => <WorkbenchSlot key={`${slot.plugin_id}:${slot.view}`} slot={slot} identity={account as any} />)}</>
}



const IdentityFlow = lazy(() => import('./identity-flow').then(m => ({default:m.IdentityFlow})))
const AccountInvitation = lazy(() => import('./account-invitation').then(m => ({default:m.AccountInvitationPage})))
const IamWorkspace = lazy(() => import('./iam-workspace').then(m => ({default:m.IamWorkspace})))

type BuildUpdateFailure = BuildUpdateBlockReason | 'persistFailed'

export default function App() {
  const generation = useRef(0)
  const params = new URLSearchParams(window.location.search)
  const [marketLoggedIn, setMarketLoggedIn] = useState(() => Boolean(getToken()))
  const release = params.get('market_install')
  if (release !== null) {
    if (!marketLoggedIn) return <Entry onEnter={()=>{}} account={null} onLogin={()=>setMarketLoggedIn(true)} onLogout={()=>setMarketLoggedIn(false)} showAdmin={false} loginGeneration={generation}/>
    return <Suspense fallback={<p role="status">正在打开安装界面…</p>}><MarketReleasePage plugin={params.get('plugin') || ''} release={release} sha={params.get('sha256') || ''}/></Suspense>
  }
  const invitation = new URLSearchParams(window.location.hash.slice(1)).get('join')
  if (invitation !== null) return <Suspense fallback={<p role="status">正在打开成员邀请…</p>}>
    <AccountInvitation token={invitation} onDone={() => window.location.replace(window.location.pathname)}/>
  </Suspense>
  const logout = params.has('sso_logout')
  const ticket = params.get(logout ? 'sso_logout' : 'sso_request')
  if (ticket !== null) return <Suspense fallback={<p role="status">正在打开统一身份入口…</p>}>
    <IdentityFlow ticket={ticket} logout={logout} renderLogin={done =>
      <Entry onEnter={() => {}} account={null} onLogin={done} onLogout={() => {}} showAdmin={false} loginGeneration={generation} />}/>
  </Suspense>
  return <ApplicationShell/>
}

function ApplicationShell() {
  const { confirm } = useDialog()
  const shell = useShellMessages()
  const shared = useMobileMessages()
  const common = useUiMessages()
  const { availableBuild, dismissAvailableBuild } = useBuildUpdateMonitor()
  const [, setBuildUpdateActivity] = useState<BuildUpdateActivity>(IDLE_BUILD_UPDATE_ACTIVITY)
  const buildUpdateActivityRef = useRef<BuildUpdateActivity>(IDLE_BUILD_UPDATE_ACTIVITY)
  const buildUpdateSnapshotRef = useRef<BuildUpdateDraftSnapshot | null>(null)
  const [buildUpdateError, setBuildUpdateError] = useState<BuildUpdateFailure | null>(null)
  const [logoutWarning, setLogoutWarning] = useState('')
  const reportBuildUpdateSnapshot = useCallback((snapshot: BuildUpdateDraftSnapshot) => {
    if (snapshot.accountKey !== conversationDraftOwnerKey(getAccount())) return
    buildUpdateSnapshotRef.current = snapshot
    buildUpdateActivityRef.current = snapshot.activity
    // The composer supplies a bounded JSON activity record, never draft contents.
    setBuildUpdateActivity(current => JSON.stringify(current) === JSON.stringify(snapshot.activity) ? current : snapshot.activity)
  }, [])
  useEffect(() => {
    const onUploadActivity = (event: Event) => {
      const detail = (event as CustomEvent<{
        accountKey?: unknown; token?: unknown; draftEpoch?: unknown; uploading?: unknown; conversationIds?: unknown
      }>).detail
      const liveAccount = getAccount()
      if (!detail || detail.accountKey !== conversationDraftOwnerKey(liveAccount) ||
        detail.token !== getToken() || detail.draftEpoch !== conversationDraftEpoch(liveAccount) ||
        typeof detail.uploading !== 'boolean' || !Array.isArray(detail.conversationIds)) return
      const conversationIds = [...new Set(detail.conversationIds.filter((id): id is string => typeof id === 'string' && id.trim().length > 0))]
      const activity = { ...buildUpdateActivityRef.current, uploading: detail.uploading, uploadingConversationIds: conversationIds }
      buildUpdateActivityRef.current = activity
      const snapshot = buildUpdateSnapshotRef.current
      if (snapshot?.accountKey === detail.accountKey) buildUpdateSnapshotRef.current = { ...snapshot, activity }
      setBuildUpdateActivity(activity)
    }
    window.addEventListener('dsh:composer-upload-activity', onUploadActivity)
    return () => window.removeEventListener('dsh:composer-upload-activity', onUploadActivity)
  }, [])
  const [identityInvalidated,setIdentityInvalidated]=useState(false)
  const [account, setAccount] = useState<AuthAccount | null>(() => getToken() ? getAccount() : null)
  useEffect(()=>registerDeclaredUiMountRequests(document,{
    owner:()=>{const token=getToken(),account=getAccount();return token&&account?.tenant_id&&account?.id?JSON.stringify([token,account.tenant_id,account.id]):''},
    request:async(path,signal)=>{const response=await fetch('/api/v1'+path,{headers:{Authorization:'Bearer '+getToken()},signal,cache:'no-store'});if(!response.ok)throw Error(`公开UI目录读取失败（${response.status}）`);return response.json()},
    render:(container,target,detail)=>{
      const renderer=createRoot(container)
      const onBack=()=>{if(typeof detail.onBack==='function')detail.onBack()}
      const context=detail.initialContext&&typeof detail.initialContext==='object'&&!Array.isArray(detail.initialContext)?detail.initialContext:undefined
      let backLabel=typeof detail.backLabel==='string'?detail.backLabel.slice(0,80):undefined
      const renderCurrent=()=>renderer.render(<DialogProvider><Suspense fallback={<AssetEmpty>正在打开页面…</AssetEmpty>}>{target.kind==='slot'
        ?<WorkbenchSlot slot={target.slot} identity={getAccount() as any} onOpen={(id,initialContext)=>{if(typeof detail.onOpen==='function')detail.onOpen(id,initialContext)}}/>
        :target.kind==='front'?<HostedPluginSurface pluginId={target.pluginId} resourceId={target.resourceId} initialContext={context} onContextChange={value=>{if(typeof detail.onContextChange==='function')detail.onContextChange(value)}} view="front" backLabel={backLabel} onBack={onBack}/>
        :<WorkbenchView onBack={onBack} onNewChat={()=>window.dispatchEvent(new Event('dsh:open-chat'))} focusTaskId={target.taskId}/>}</Suspense></DialogProvider>)
      renderCurrent()
      let dead=false;return {destroy(){if(dead)return;dead=true;renderer.unmount()},setBackLabel(text:string){
        if(dead||target.kind!=='front'||backLabel===text)return
        backLabel=text;renderCurrent()
      }}
    }
  }),[account?.id,account?.tenant_id])

  const [authRestore, setAuthRestore] = useState<'checking' | 'ready' | 'failed'>(() => getToken() ? 'checking' : 'ready')
  useEffect(()=>localizationHost.start(),[])
  useEffect(()=>{void localizationHost.client.refresh().catch(()=>{})},[account?.id,account?.tenant_id,authRestore])
  const [authRetry, setAuthRetry] = useState(0)
  const authGeneration = useRef(0)
  const navigationGeneration = useRef(0)
  const [draftViewGeneration, setDraftViewGeneration] = useState(0)
  const conversationRequestSequence = useRef(0)
  const acknowledgedConversation = useRef<{id: string; owner: string; generation: number} | null>(null)
  const projectRequestSequence = useRef(0)
  const conversationPendingGeneration = useRef<number | null>(null)
  const projectPendingGeneration = useRef<number | null>(null)
  const professionalConversationRequestSequence = useRef(0)
  const freshLoginPendingRef = useRef(false)
  // 清单第 2 项：卸载时递增代次，使在途登录响应失效，避免离开页面后被旧响应重新登录。
  useEffect(() => () => { authGeneration.current += 1 }, [])
  const authRestoreRef = useRef(authRestore)
  authRestoreRef.current = identityInvalidated ? 'checking' : authRestore
  const [mode, setModeRaw] = useState<Mode>('entry')
  const pluginLeave = usePluginLeaveGuard(confirm)
  const modeRef = useRef(mode); modeRef.current = mode
  const [navigationSnapshot, setNavigationSnapshot] = useState<NavigationSnapshot | null>(null)
  useNavigationLocalization(authRestore === 'ready' && !identityInvalidated ? navigationSnapshot : null)
  const navigationSnapshotRef = useRef<NavigationSnapshot | null>(navigationSnapshot)
  const navigationRefreshRef = useRef<{ generation: number; controller: AbortController | null }>({ generation: 0, controller: null })
  const [navigationError, setNavigationError] = useState('')
  const [configurationTab,setConfigurationTab]=useState<'apikey'|'storage'>('apikey')
  const setMode = (next: Mode) => {
    const token = getToken(), generation = authGeneration.current
    if (authRestoreRef.current !== 'ready' || !token) return
    if (next === 'admin' && (!canAccessAdmin() || !navigationSnapshot || !navigationEntries(navigationSnapshot, 'admin', getAccount()?.permissions || [], true).some(entry => navigationRoute(entry)))) return
    if (next !== modeRef.current) {
      navigationGeneration.current += 1
      void pluginLeave.leave(() => {
        if (authRestoreRef.current === 'ready' && authGeneration.current === generation && getToken() === token) {
          setFullProfessionalPluginFront(null)
          setModeRaw(next)
        }
      })
    }
  }
  const [navigationReady, setNavigationReady] = useState(false)
  const shellUrlRestoring = useRef(true)
  const shellUrlCurrent = useRef('')
  const [frontToolLocation, setFrontToolLocation] = useState<{tool:string|null;resourceId:string|null}>({tool:null,resourceId:null})
  const [pluginPage, setPluginPage] = useState<string|null>(null)
  const platformDirectory = usePlatformDirectory(mode === 'admin' && account && navigationReady && authRestore === 'ready' && !identityInvalidated
    ? JSON.stringify([account.tenant_id, account.id]) : null)
  const restoredPluginContext = useRef<Record<string,unknown>|undefined>()
  const [pendingToolResourceId, setPendingToolResourceId] = useState<string|null>(null)
  const restoredSelectionRef = useRef(false)
  const shareReturnRef = useRef<{ mode: 'front' | 'admin'; fview: FrontView; frontEntryId: string | null; pendingFrontPlugin: string | null; aview: AdminView; adminEntryId: string | null; pendingToolAdmin: string | null } | null>(null)
  const fileReturnRef = useRef<PrivateRouteReturn | null>(null)
  const logout = () => {
    const currentAccount = account || getAccount()
    window.history.replaceState(null, '', window.location.pathname + window.location.hash)
    shellUrlRestoring.current = true
    authGeneration.current += 1
    freshLoginPendingRef.current = false
    navigationRefreshRef.current.generation += 1
    navigationRefreshRef.current.controller?.abort()
    navigationGeneration.current += 1
    conversationRequestSequence.current += 1
    projectRequestSequence.current += 1
    professionalConversationRequestSequence.current += 1
    setFullProfessionalPluginFront(null)
    autoSelectedRef.current = false
    restoredSelectionRef.current = false
    conversationsRef.current = []
    setConversations([]); setProjects([]); setCurrentConvId(null); setPendingProjectId(null); setPendingProfessionalDraft(null)
    setProjectsLoading(false); setProjectsError(''); setNewConversationPending(false); setNewConversationError('')
    setPrompt(null); setPromptError(''); setDeepLinkConvId(null)
    setPendingTool(null); setPendingTaskId(null); setPendingResourceId(null); setPendingCapabilityId(null); setPendingToolAdmin(null)
    setFview('chat')
    setFrontActionError('')
    buildUpdateSnapshotRef.current = null
    buildUpdateActivityRef.current = IDLE_BUILD_UPDATE_ACTIVITY
    setBuildUpdateActivity(IDLE_BUILD_UPDATE_ACTIVITY)
    try { pluginLeave.setDirty(false) } catch { /* Logout must still unmount the old view. */ }
    setAccount(null)
    setModeRaw('entry'); setNavigationReady(false); setAuthRestore('ready')
    let cleanup: ReturnType<typeof clearConversationDrafts> | 'unprotected' = 'unprotected'
    try {
      if (currentAccount) cleanup = clearConversationDrafts(currentAccount)
    } catch { /* Cleanup failure cannot keep the account view mounted. */ }
    let authStorageCleared = true
    try { clearShellLocation(currentAccount) } catch { authStorageCleared = false }
    try { void revokeSessionAndClearAuth() } catch { authStorageCleared = false }
    const warnings: string[] = []
    if (cleanup === 'isolated') warnings.push('部分会话草稿暂时无法删除，账号已退出；账号专属标记已隔离残留草稿，之后读取时会继续清理。')
    if (cleanup === 'unprotected') warnings.push('账号已退出，但浏览器无法确认草稿已清理或隔离；存储恢复前无法保证旧草稿不会再次出现。')
    if (!authStorageCleared) warnings.push('浏览器认证存储无法确认已清除；当前页面已退出，但刷新后可能恢复旧登录。')
    clearLegacyShellPreferences()
    navigationSnapshotRef.current = null; setNavigationSnapshot(null); setNavigationError('')
    setShareId(null); setFileId(null); fileReturnRef.current = null; shareReturnRef.current = null
    setLogoutWarning(warnings.join(' '))
  }
  const [deepLinkConvId, setDeepLinkConvId] = useState<string | null>(null)
  const [shareId, setShareId] = useState<string | null>(null)
  const [fileId, setFileId] = useState<string | null>(null)
  const isMobile = useIsMobile()
  useEffect(() => {
    // 另一标签页切换账号时卸载整个旧视图，避免旧状态继续使用新凭证。
    let reloading = false
    const accountChanged = (event: StorageEvent) => {
      if (reloading || event.storageArea !== localStorage) return
      if (event.key === null || (['dsh_token', 'dsh_account'].includes(event.key) && event.oldValue !== event.newValue)) {
        reloading = true
        authGeneration.current += 1
        authRestoreRef.current = 'checking'
        setFileId(null); fileReturnRef.current = null; setShareId(null); shareReturnRef.current = null; setFview('chat')
        flushSync(()=>setIdentityInvalidated(true))
        pluginLeave.setDirty(false)
        window.location.reload()
      }
    }
    window.addEventListener('storage', accountChanged)
    return () => window.removeEventListener('storage', accountChanged)
  }, [])
  // 恢复会话：先校验身份，再读取同一身份的有效导航；失败不回退成静态菜单。
  useEffect(() => {
    const token = getToken()
    if (!token) { navigationSnapshotRef.current = null; setAccount(null); setNavigationSnapshot(null); setNavigationReady(false); setAuthRestore('ready'); return }
    const generation = ++authGeneration.current
    let cancelled = false
    const controller = new AbortController()
    setAuthRestore('checking')
    navigationSnapshotRef.current = null; setNavigationSnapshot(null); setNavigationError(''); setNavigationReady(false)
    void (async () => {
      try {
        const identityResponse = await fetch('/api/v1/auth/me', { signal: controller.signal })
        if (!identityResponse.ok) throw new NavigationRequestError(identityResponse.status === 401 ? 'invalid_credentials' : `登录状态校验失败（HTTP ${identityResponse.status}）`, identityResponse.status)
        const d = await identityResponse.json()
        if (cancelled || generation !== authGeneration.current || getToken() !== token) return
        if (!d || !(d.account_id || d.id) || !d.tenant_id || !Array.isArray(d.permissions)) throw new Error('connection_failed')
        const currentAccount = { ...d, id: d.account_id || d.id }
        const snapshot = await fetchNavigationSnapshot(fetch, token, controller.signal)
        if (cancelled || generation !== authGeneration.current || getToken() !== token) return
        const frontEntries = navigationEntries(snapshot, 'front', currentAccount.permissions, true)
        const adminEntries = navigationEntries(snapshot, 'admin', currentAccount.permissions, true)
        const validFront = frontEntries.filter(entry => { const route = navigationRoute(entry); return Boolean(route && (!isMobile || resolveAppMobileRoute(route.view) === route.view)) })
        const validAdmin = adminEntries.filter(entry => navigationRoute(entry))
        setAuth(token, currentAccount)
        setAccount(currentAccount)
        clearLegacyShellPreferences()
        navigationSnapshotRef.current = snapshot
        setNavigationSnapshot(snapshot)
        setNavigationError('')
        const entryQuery = new URLSearchParams(window.location.search)
        const linkedConvId = entryQuery.get('dsh_view') === 'chat' ? entryQuery.get('conversation_id') : null
        const location = readShellLocation(currentAccount, undefined, new Set(validAdmin.map(entry => entry.id)))
        shellUrlRestoring.current = true
        setPluginPage(location?.pluginPage || null)
        restoredPluginContext.current = location ? {page:location.pluginPage,front_key:location.pendingFrontTool,
          tool_id:location.pendingToolResourceId,task_id:location.pendingTaskId} : undefined
        setFrontToolLocation({tool:location?.pendingFrontTool || null,resourceId:location?.pendingToolResourceId || null})
        setPendingToolResourceId(location?.pendingToolResourceId || null)
        const findFrontEntry = (id?: string | null, legacyView?: string, pluginId?: string | null) =>
          (id ? validFront.find(entry => entry.id === id) : undefined) ||
          (pluginId ? validFront.find(entry => entry.binding.kind === 'hosted-plugin' && entry.binding.plugin_id === pluginId) : undefined) ||
          (legacyView ? validFront.find(entry => navigationRoute(entry)?.view === legacyView) : undefined) ||
          (validFront.find(entry => entry.id === snapshot.config.frontDefault) || validFront.find(entry => entry.id === 'chat') || validFront[0])
        const findAdminEntry = (id?: string | null, legacyView?: string, pluginId?: string | null) =>
          (id ? validAdmin.find(entry => entry.id === id) : undefined) ||
          (pluginId ? validAdmin.find(entry => entry.binding.kind === 'hosted-plugin' && entry.binding.plugin_id === pluginId) : undefined) ||
          (legacyView ? validAdmin.find(entry => navigationRoute(entry)?.view === legacyView) : undefined) ||
          (defaultNavigationEntry(snapshot, 'admin', currentAccount.permissions) || undefined)
        const frontEntry = findFrontEntry(location?.frontEntryId, location?.fview, location?.pendingFrontPlugin)
        const adminEntry = findAdminEntry(location?.adminEntryId, location?.aview, location?.pendingToolAdmin)
        const frontRoute = frontEntry ? navigationRoute(frontEntry) : null
        const adminRoute = adminEntry ? navigationRoute(adminEntry) : null
        if (frontRoute?.side === 'front') {
          setFview(frontRoute.view)
          setPendingFrontPlugin(frontRoute.view === 'plugin' ? frontRoute.pluginId || null : null)
          setFrontEntryId(frontEntry?.id || null)
        }
        if (adminRoute?.side === 'admin') {
          setAviewRaw(adminRoute.view)
          setPendingToolAdmin(adminRoute.view === 'pluginadmin' ? adminRoute.pluginId || null : location?.pendingToolAdmin || null)
          setAdminEntryId(adminEntry?.id || null)
        } else {
          setAviewRaw('tenant'); setAdminEntryId(null); setPendingToolAdmin(null)
        }
        const shareParams = new URLSearchParams(window.location.search)
        const shareValues = shareParams.getAll('share')
        const rawShareId = shareValues.length === 1 ? shareValues[0] : null
        const savedShareId = isConversationShareId(rawShareId) ? rawShareId.toLowerCase() : null
        const fileTarget = readFileTarget(window.location.search)
        const hasFileTarget = shareParams.getAll('file').length > 0
        const hasShareTarget = shareValues.length > 0
        const restoreShellRoute = () => {
          setFileId(null); fileReturnRef.current = null; setShareId(null)
          const restoreAdmin = !isMobile && location?.mode === 'admin' && canAccessAdmin() && adminRoute?.side === 'admin'
          const enterConfiguredFront = freshLoginPendingRef.current && !location && frontRoute?.side === 'front'
          setModeRaw(isMobile ? 'front' : enterConfiguredFront ? 'front' : location ? (restoreAdmin ? 'admin' : location.mode === 'entry' ? 'entry' : 'front') : 'entry')
          if (location) {
            restoredSelectionRef.current = true
            autoSelectedRef.current = true
            setCurrentConvId(location.currentConvId); setPendingProjectId(location.pendingProjectId)
            setPendingResourceId(location.pendingResourceId); setPendingCapabilityId(location.pendingCapabilityId)
            setPendingTaskId(location.pendingTaskId)
            setPendingTool(null)
            if (location.pendingTaskId) setPendingTool('auto')
            if (location.pendingFrontTool) setPendingTool(location.pendingFrontTool)
            if (isMobile && linkedConvId && location.fview === 'chat' && location.currentConvId === linkedConvId) setDeepLinkConvId(location.currentConvId)
          } else {
            restoredSelectionRef.current = false
            setCurrentConvId(null); setPendingProjectId(null); setPendingResourceId(null); setPendingCapabilityId(null); setPendingTaskId(null)
            if ((isMobile || enterConfiguredFront) && frontRoute?.side === 'front') setModeRaw('front')
          }
        }
        if (hasFileTarget && (fileTarget.kind !== 'valid' || hasShareTarget)) {
          shareParams.delete('file'); shareParams.delete('share')
          window.history.replaceState(window.history.state, '', `${window.location.pathname}${shareParams.toString() ? `?${shareParams}` : ''}${window.location.hash}`)
          shareReturnRef.current = null
          restoreShellRoute()
        } else if (fileTarget.kind === 'valid') {
          const restoreAdmin = !isMobile && location?.mode === 'admin' && canAccessAdmin() && adminRoute?.side === 'admin'
          fileReturnRef.current = {
            mode: restoreAdmin ? 'admin' : 'front',
            fview: frontRoute?.side === 'front' ? frontRoute.view : 'chat',
            frontEntryId: frontEntry?.id || null,
            pendingFrontPlugin: frontRoute?.view === 'plugin' ? frontRoute.pluginId || null : null,
            aview: adminRoute?.side === 'admin' ? adminRoute.view : 'tenant',
            adminEntryId: adminEntry?.id || null,
            pendingToolAdmin: adminRoute?.view === 'pluginadmin' ? adminRoute.pluginId || null : location?.pendingToolAdmin || null,
            currentConvId: location?.currentConvId || null,
            pendingProjectId: location?.pendingProjectId || null,
            pendingResourceId: location?.pendingResourceId || null,
            pendingCapabilityId: location?.pendingCapabilityId || null,
            pendingTaskId: location?.pendingTaskId || null,
            deepLinkConvId: isMobile && linkedConvId && location?.fview === 'chat' && location.currentConvId === linkedConvId ? location.currentConvId : null,
            hasSavedLocation: Boolean(location),
          }
          shareReturnRef.current = null
          setShareId(null); setFileId(fileTarget.fileId); setModeRaw('front'); setFview('file')
        } else {
          if (hasShareTarget && !savedShareId) {
            shareParams.delete('share')
            window.history.replaceState(window.history.state, '', `${window.location.pathname}${shareParams.toString() ? `?${shareParams}` : ''}${window.location.hash}`)
          }
          if (savedShareId) {
          shareReturnRef.current = {
            mode: location?.mode === 'admin' && adminRoute?.side === 'admin' && canAccessAdmin() && !isMobile ? 'admin' : 'front',
            fview: frontRoute?.side === 'front' ? frontRoute.view : 'chat', frontEntryId: frontEntry?.id || null,
            pendingFrontPlugin: frontRoute?.view === 'plugin' ? frontRoute.pluginId || null : null,
            aview: adminRoute?.side === 'admin' ? adminRoute.view : 'tenant', adminEntryId: adminEntry?.id || null,
            pendingToolAdmin: adminRoute?.view === 'pluginadmin' ? adminRoute.pluginId || null : null,
          }
          setShareId(savedShareId); setModeRaw('front'); setFview('share')
          } else restoreShellRoute()
        }
        freshLoginPendingRef.current = false
        setNavigationReady(true)
        setAuthRestore('ready')
      } catch (error) {
        if (cancelled || generation !== authGeneration.current || getToken() !== token) return
        setAccount(null); setModeRaw('entry'); setNavigationReady(false)
        const status = error instanceof NavigationRequestError ? error.status : undefined
        if (status === 401 || (error instanceof Error && error.message === 'invalid_credentials')) {
          freshLoginPendingRef.current = false
          setFileId(null); fileReturnRef.current = null; setFview('chat')
          clearShellLocation(getAccount()); clearAuth(); setAuthRestore('ready')
        } else {
          setNavigationError(status === 403 ? '当前账号无权读取有效导航（HTTP 403）。' : error instanceof Error ? error.message : '导航读取失败')
          setAuthRestore('failed')
        }
      }
    })()
    return () => { cancelled = true; controller.abort() }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authRetry])
  const [fview, setFview] = useState<FrontView>('chat')
  const [settingsOverlay, setSettingsOverlay] = useState<null | {tab:'settings'|'memory'}>(null)
  // 桌面用浮层，手机壳直接渲染 set 路由的个人设置页。
  useEffect(()=>{
    if (isMobile || mode !== 'front' || fview !== 'set') return
    setSettingsOverlay(current=>current||{tab:'settings'})
    setFview('chat')
  },[isMobile,mode,fview])
  // 个人设置作为浮层覆盖当前页面，不切路由（Ben 2026-11-08）
  // 个人设置改为覆盖在当前页面上的浮层（Ben 2026-11-08），不再切路由变空白页
  const [dialogueTarget,setDialogueTarget]=useState<PersonalSettingsTarget|null>(null)
  const [frontEntryId, setFrontEntryId] = useState<string | null>(null)
  const [pendingFrontPlugin, setPendingFrontPlugin] = useState<string | null>(null)
  const [pendingTool, setPendingTool] = useState<string | null>(null)
  const [pendingTaskId, setPendingTaskId] = useState<string | null>(null)
  const legacyBoardContext=useMemo(()=>({front_key:pendingTool,tool_id:pendingToolResourceId,task_id:pendingTaskId,page:pluginPage}),[pendingTool,pendingToolResourceId,pendingTaskId,pluginPage])
  useEffect(() => {
    if (isMobile && fview !== resolveAppMobileRoute(fview)) setFview(resolveAppMobileRoute(fview))
  }, [isMobile, fview])
  useEffect(() => { if (fview !== 'board' && fview !== 'plugin' && pendingTaskId) setPendingTaskId(null) }, [fview, pendingTaskId])
  useEffect(() => {
    const handler = (e: Event) => {
      if (isMobile) { setFview('chat'); setMode('front'); return }
      setFview('board'); setPendingTool((e as CustomEvent).detail || null); setMode('front')
    }
    window.addEventListener('dsh:open-tool', handler)
    return () => window.removeEventListener('dsh:open-tool', handler)
  }, [isMobile])
  useEffect(() => {
    // 能力中心资源卡片 → 跳到资源列表（决定账 #41 前台能力中心统一能力+资源）
    const handler = () => { setFview(isMobile ? 'chat' : 'res'); setMode('front') }
    window.addEventListener('dsh:open-resource', handler)
    return () => window.removeEventListener('dsh:open-resource', handler)
  }, [isMobile])
  useEffect(() => {
    // 插件治理卡片 → 直接进后台能力/资源详情（复用管理功能，跳过列表页）
    const openCap = (e: Event) => {
      if (isMobile) { setFview('chat'); setMode('front'); return }
      setPendingCapabilityId((e as CustomEvent).detail || null); setAview('acap'); setMode('admin')
    }
    const openRes = (e: Event) => {
      if (isMobile) { setFview('chat'); setMode('front'); return }
      setPendingResourceId((e as CustomEvent).detail || null); setAview('ares'); setMode('admin')
    }
    const openToolAdmin = (e: Event) => {
      if (isMobile) { setFview('chat'); setMode('front'); return }
      setPendingToolAdmin((e as CustomEvent).detail || null); setAview('tooladmin'); setMode('admin')
    }
    window.addEventListener('dsh:open-capability', openCap)
    window.addEventListener('dsh:open-resource-admin', openRes)
    window.addEventListener('dsh:open-tool-admin', openToolAdmin)
    return () => { window.removeEventListener('dsh:open-capability', openCap); window.removeEventListener('dsh:open-resource-admin', openRes); window.removeEventListener('dsh:open-tool-admin', openToolAdmin) }
  }, [isMobile])
  useEffect(() => {
    const center = () => { setDialogueTarget(null); setMode('front'); setFview(isMobile ? 'chat' : 'cap') }
    const personal = (event:Event) => {
      const target=personalSettingsTarget((event as CustomEvent).detail)
      if(!target)return
      void pluginLeave.leave(()=>{setDialogueTarget(target);setFullProfessionalPluginFront(null);setModeRaw('front');setSettingsOverlay({tab:target.tab})})
    }
    const publish = () => {
      if (isMobile) { setMode('front'); setFview('chat'); return }
      setMode('admin'); setAview('pub')
    }
    window.addEventListener('dsh:open-center', center)
    window.addEventListener('dsh:dialogue-management', personal)
    window.addEventListener('dsh:open-publish', publish)
    return () => { window.removeEventListener('dsh:open-center', center); window.removeEventListener('dsh:dialogue-management', personal); window.removeEventListener('dsh:open-publish', publish) }
  }, [isMobile])
  const [aview, setAviewRaw] = useState<AdminView>('tenant')
  const [adminEntryId, setAdminEntryId] = useState<string | null>(null)
  const aviewRef = useRef(aview); aviewRef.current = aview
  const setAview = (next: AdminView) => { if (next !== aviewRef.current) void pluginLeave.leave(() => setAviewRaw(next)) }
  const [assetNavOpen, setAssetNavOpen] = useState(false)
  const isAssetPage = mode === 'admin' ? aview === 'host' : mode === 'front' && (fview === 'cap' || fview === 'board')
  useEffect(() => { setAssetNavOpen(false) }, [mode, fview, aview])
  useEffect(() => {
    if (!assetNavOpen) return
    const close = (event: KeyboardEvent) => { if (event.key === 'Escape') setAssetNavOpen(false) }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [assetNavOpen])
  const [conversations, setConversations] = useState<Conv[]>([])
  const conversationsRef = useRef<Conv[]>(conversations)
  conversationsRef.current = conversations
  const [projects, setProjects] = useState<Project[]>([])
  const [projectsLoading, setProjectsLoading] = useState(false)
  const [projectListReadyFor, setProjectListReadyFor] = useState<number | null>(null)
  const [projectsError, setProjectsError] = useState('')
  const [newConversationPending, setNewConversationPending] = useState(false)
  const [newConversationError, setNewConversationError] = useState('')
  const professionalProfilesOwner = useRef('')
  const [professionalProfiles, setProfessionalProfiles] = useState<ProfessionalDialogueProfile[]>([])
  const [pendingProfessionalDraft, setPendingProfessionalDraft] = useState<ProfessionalDialogueProfile | null>(null)
  const [currentConvId, setCurrentConvId] = useState<string | null>(null)
  const [fullProfessionalPluginFront, setFullProfessionalPluginFront] = useState<FullProfessionalPluginFront | null>(null)
  const [pendingProjectId, setPendingProjectId] = useState<string | null>(null)
  const [pendingResourceId, setPendingResourceId] = useState<string | null>(null)
  const [pendingCapabilityId, setPendingCapabilityId] = useState<string | null>(null)
  const [showNav, setShowNav] = useState(false) // 窄窗汉堡菜单展开状态
  const [pendingToolAdmin, setPendingToolAdmin] = useState<string | null>(null)
  const [shareDialogConvId, setShareDialogConvId] = useState<string | null>(null)
  const [operationError, setOperationError] = useState('')
  const [operationNotice, setOperationNotice] = useState<{key: string; params?: Record<string, number>} | null>(null)
  const operationScopeKey = JSON.stringify([account?.tenant_id, account?.id, mode, fview, frontEntryId, pendingFrontPlugin, aview, adminEntryId, pendingToolAdmin, shareId, currentConvId, pendingProjectId])
  const operationScope = useRef({ key: operationScopeKey, generation: 0 })
  if (operationScope.current.key !== operationScopeKey) {
    operationScope.current = { key: operationScopeKey, generation: operationScope.current.generation + 1 }
  }
  useEffect(() => {
    setOperationError('')
    setOperationNotice(null)
  }, [operationScopeKey])
  const liveNavigationRouteRef = useRef({ mode, fview, frontEntryId, pendingFrontPlugin, aview, adminEntryId, pendingToolAdmin, shareId })
  liveNavigationRouteRef.current = { mode, fview, frontEntryId, pendingFrontPlugin, aview, adminEntryId, pendingToolAdmin, shareId }
  useEffect(() => {
    if (authRestore !== 'ready' || !navigationReady || !account?.id || !account.tenant_id || !navigationSnapshot) return

    let disposed = false
    let refreshScheduled = false
    const expectedIdentity = { accountId: account.id, tenantId: account.tenant_id }
    const isCurrent = (generation: number, token: string, capturedAuthGeneration: number) => {
      const stored = getAccount()
      return !disposed && generation === navigationRefreshRef.current.generation && capturedAuthGeneration === authGeneration.current &&
        authRestoreRef.current === 'ready' && getToken() === token &&
        stored?.id === expectedIdentity.accountId && stored?.tenant_id === expectedIdentity.tenantId
    }
    const clearInvalidSession = () => {
      const stored = getAccount()
      if (stored?.id !== expectedIdentity.accountId || stored?.tenant_id !== expectedIdentity.tenantId) return
      navigationRefreshRef.current.generation += 1
      navigationRefreshRef.current.controller?.abort()
      navigationRefreshRef.current.controller = null
      authGeneration.current += 1
      clearShellLocation(stored)
      clearAuth()
      pluginLeave.setDirty(false)
      navigationSnapshotRef.current = null
      setAccount(null); setNavigationSnapshot(null); setNavigationError(''); setShareId(null); setFileId(null)
      shareReturnRef.current = null; fileReturnRef.current = null; setFview('chat')
      setModeRaw('entry'); setNavigationReady(false); setAuthRestore('ready')
    }
    const reconcileRoute = (snapshot: NavigationSnapshot, currentAccount: AuthAccount) => {
      const current = liveNavigationRouteRef.current
      if (current.mode === 'front' && (current.fview === 'share' || current.fview === 'file')) return
      const frontLegalEntries = navigationEntries(snapshot, 'front', currentAccount.permissions, true).filter(entry => navigationRoute(entry))
      const adminLegalEntries = navigationEntries(snapshot, 'admin', currentAccount.permissions, true).filter(entry => navigationRoute(entry))
      const matchesFrontRoute = (entry: VisibleNavigationEntry) => {
        const route = navigationRoute(entry)
        return route?.side === 'front' && route.view === current.fview && (route.view !== 'plugin' || route.pluginId === current.pendingFrontPlugin)
      }
      const matchesAdminRoute = (entry: VisibleNavigationEntry) => {
        const route = navigationRoute(entry)
        return route?.side === 'admin' && route.view === current.aview && (route.view !== 'pluginadmin' || route.pluginId === current.pendingToolAdmin)
      }
      const matchingFront = (current.frontEntryId && frontLegalEntries.find(entry => entry.id === current.frontEntryId && matchesFrontRoute(entry))) || frontLegalEntries.find(matchesFrontRoute)
      const matchingAdmin = (current.adminEntryId && adminLegalEntries.find(entry => entry.id === current.adminEntryId && matchesAdminRoute(entry))) || adminLegalEntries.find(matchesAdminRoute)
      const fallbackFront = () => {
        const preferred = snapshot.config.frontDefault
        const fallback = frontLegalEntries.find(entry => entry.id === preferred) || frontLegalEntries.find(entry => entry.id === 'chat') || frontLegalEntries.find(entry => entry.placement === 'sidebar')
        const route = fallback && navigationRoute(fallback)
        setFrontEntryId(fallback?.id || null)
        setPendingFrontPlugin(route?.view === 'plugin' ? route.pluginId || null : null)
        if (route?.side === 'front') { setFview(route.view); setModeRaw('front') }
        else setModeRaw('entry')
      }
      if (current.mode === 'front') {
        if (matchingFront) {
          if (current.frontEntryId !== matchingFront.id) setFrontEntryId(matchingFront.id)
          return
        }
        fallbackFront()
      } else if (current.mode === 'admin' && (!canAccessAdmin() || !matchingAdmin)) {
        setAdminEntryId(null); setPendingToolAdmin(null)
        fallbackFront()
      } else if (current.mode === 'admin' && matchingAdmin && current.adminEntryId !== matchingAdmin.id) {
        setAdminEntryId(matchingAdmin.id)
      }
    }
    const refresh = async () => {
      const token = getToken()
      const stored = getAccount()
      if (!token || stored?.id !== expectedIdentity.accountId || stored?.tenant_id !== expectedIdentity.tenantId || authRestoreRef.current !== 'ready') return
      const generation = ++navigationRefreshRef.current.generation
      navigationRefreshRef.current.controller?.abort()
      const controller = new AbortController()
      navigationRefreshRef.current.controller = controller
      const authGenerationAtStart = authGeneration.current
      let verifiedAccount: AuthAccount | null = null
      try {
        const identityResponse = await fetch('/api/v1/auth/me', { signal: controller.signal })
        if (!identityResponse.ok) throw new NavigationRequestError(identityResponse.status === 401 ? 'invalid_credentials' : `登录状态校验失败（HTTP ${identityResponse.status}）`, identityResponse.status)
        const identityData = await identityResponse.json()
        if (!isCurrent(generation, token, authGenerationAtStart)) return
        const accountId = identityData?.account_id || identityData?.id
        if (!identityData || typeof accountId !== 'string' || !accountId || typeof identityData.tenant_id !== 'string' || !identityData.tenant_id || !Array.isArray(identityData.permissions)) {
          throw new Error('无法验证最新账号身份，继续使用上次已验证状态。')
        }
        if (accountId !== expectedIdentity.accountId || identityData.tenant_id !== expectedIdentity.tenantId) {
          clearInvalidSession()
          return
        }
        verifiedAccount = { ...identityData, id: accountId } as AuthAccount
        if (JSON.stringify(getAccount()) !== JSON.stringify(verifiedAccount)) setAuth(token, verifiedAccount)
        setAccount(previous => JSON.stringify(previous) === JSON.stringify(verifiedAccount) ? previous : verifiedAccount)
        const lastVerifiedSnapshot = navigationSnapshotRef.current
        if (lastVerifiedSnapshot) reconcileRoute(lastVerifiedSnapshot, verifiedAccount)
        const fetchedSnapshot = await fetchNavigationSnapshot(fetch, token, controller.signal)
        if (!isCurrent(generation, token, authGenerationAtStart)) return
        const previousSnapshot = navigationSnapshotRef.current
        const snapshot = previousSnapshot && fetchedSnapshot.revision < previousSnapshot.revision ? previousSnapshot : fetchedSnapshot

        if (snapshot !== previousSnapshot) {
          navigationSnapshotRef.current = snapshot
          setNavigationSnapshot(snapshot)
        }
        setNavigationError('')
        reconcileRoute(snapshot, verifiedAccount)
      } catch (error) {
        if (!isCurrent(generation, token, authGenerationAtStart)) return
        const status = error instanceof NavigationRequestError ? error.status : undefined
        if (status === 401 || (error instanceof Error && error.message === 'invalid_credentials')) {
          clearInvalidSession()
          return
        }
        const lastSnapshot = navigationSnapshotRef.current
        if (verifiedAccount && lastSnapshot) reconcileRoute(lastSnapshot, verifiedAccount)
        setNavigationError(status === 403 ? '当前账号暂时无权读取最新导航，继续使用已验证配置。' : error instanceof Error ? error.message : '导航刷新失败，继续使用已验证配置。')
      } finally {
        if (generation === navigationRefreshRef.current.generation && navigationRefreshRef.current.controller === controller) navigationRefreshRef.current.controller = null
      }
    }
    const scheduleRefresh = () => {
      if (refreshScheduled || disposed) return
      refreshScheduled = true
      Promise.resolve().then(() => {
        refreshScheduled = false
        if (!disposed) void refresh()
      })
    }
    const onStorage = (event: StorageEvent) => {
      if (event.storageArea === localStorage && event.key === NAVIGATION_REFRESH_STORAGE_KEY) scheduleRefresh()
    }
    const onVisible = () => { if (document.visibilityState === 'visible') scheduleRefresh() }
    window.addEventListener(NAVIGATION_CHANGE_EVENT, scheduleRefresh)
    window.addEventListener(PLUGIN_DISPLAY_CHANGE_EVENT, scheduleRefresh)
    window.addEventListener('focus', scheduleRefresh)
    window.addEventListener('storage', onStorage)
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      disposed = true
      navigationRefreshRef.current.generation += 1
      navigationRefreshRef.current.controller?.abort()
      navigationRefreshRef.current.controller = null
      window.removeEventListener(NAVIGATION_CHANGE_EVENT, scheduleRefresh)
      window.removeEventListener(PLUGIN_DISPLAY_CHANGE_EVENT, scheduleRefresh)
      window.removeEventListener('focus', scheduleRefresh)
      window.removeEventListener('storage', onStorage)
      document.removeEventListener('visibilitychange', onVisible)
    }
    // The refresh callback reads the latest navigation snapshot and route through refs.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authRestore, navigationReady, account?.id, account?.tenant_id])
  useEffect(() => {
    // Management pages can open a plugin's professional front and create work too.
    if (!account) { setProfessionalProfiles([]); return }
    const token = getToken(), controller = new AbortController()
    fetch('/api/v1/dialogue-profiles', {headers: {Authorization: 'Bearer ' + token}, signal: controller.signal})
      .then(async response => {
        if (!response.ok) throw new Error('专业会话类型读取失败')
        const body = await response.json()
        const rows = Array.isArray(body?.profiles) ? body.profiles : []
        if (!controller.signal.aborted && token === getToken()) {
          professionalProfilesOwner.current = conversationDraftOwnerKey(account)
          setProfessionalProfiles(rows.filter((profile: any) =>
            typeof profile?.id === 'string' && typeof profile?.label === 'string' && typeof profile?.provider === 'string'))
        }
      })
      .catch(() => { if (!controller.signal.aborted) setProfessionalProfiles([]) })
    return () => controller.abort()
  }, [account?.id, account?.tenant_id])
  useEffect(() => {
    let disposed = false, release: (() => void) | undefined
    void import('./professional-shell').then(({registerProfessionalFullView}) => {
      if (!disposed) release = registerProfessionalFullView({mode, view: fview, currentConversationId: currentConvId,
        conversations: conversationsRef, profiles: professionalProfiles}, setFullProfessionalPluginFront)
    })
    return () => { disposed = true; release?.() }
  }, [mode, fview, currentConvId, professionalProfiles])
  const frontEntries = navigationSnapshot ? navigationEntries(navigationSnapshot, 'front', account?.permissions || [], false, navigationLabel).filter(entry => navigationRoute(entry)) : []
  const adminEntries = navigationSnapshot ? navigationEntries(navigationSnapshot, 'admin', account?.permissions || [], false, navigationLabel).filter(entry => navigationRoute(entry)) : []
  const frontLegalEntries = navigationSnapshot ? navigationEntries(navigationSnapshot, 'front', account?.permissions || [], true, navigationLabel).filter(entry => navigationRoute(entry)) : []
  const adminLegalEntries = navigationSnapshot ? navigationEntries(navigationSnapshot, 'admin', account?.permissions || [], true, navigationLabel).filter(entry => navigationRoute(entry)) : []
  const frontGroups = navigationSnapshot ? navigationGroups(navigationSnapshot, 'front', navigationLabel) : []
  const adminGroups = navigationSnapshot ? navigationGroups(navigationSnapshot, 'admin', navigationLabel) : []
  const frontBottom = frontEntries.filter(entry => entry.placement === 'bottom' && entry.id !== 'chat' && !entry.workspace_mode)
  const adminBottom = adminEntries.filter(entry => entry.placement === 'bottom')
  const chatConfig = navigationSnapshot?.config.chat || {}
  const frontNavConfig = navigationSnapshot?.config.nav?.front || {}
  const adminNavConfig = navigationSnapshot?.config.nav?.admin || {}
  // Ben 2026-11-08：前台上下文侧栏折叠状态由侧栏持有，这里只镜像用于渲染「展开侧栏」。
  const [headIdNotice, setHeadIdNotice] = useState('')
  const [frontSidebarCollapsed, setFrontSidebarCollapsed] = useState(() => {
    try { return localStorage.getItem(scopedPreferenceKey('front', 'collapsed')) === '1' } catch { return false }
  })
  const [frontSidebarToggleRequest, setFrontSidebarToggleRequest] = useState(0)
  // 页头折叠按钮：窄屏走汉堡抽屉、或配置 allowCollapse=false 时不渲染，避免死控件
  const narrowDrawer = useIsNarrowDrawer()
  const frontCollapseAllowed = frontNavConfig.allowCollapse !== false && !narrowDrawer

  const frontRouteMatches = (entry: VisibleNavigationEntry) => {
    const route = navigationRoute(entry)
    return route?.side === 'front' && route.view === fview && (route.view !== 'plugin' || route.pluginId === pendingFrontPlugin)
  }
  const adminRouteMatches = (entry: VisibleNavigationEntry) => {
    const route = navigationRoute(entry)
    return route?.side === 'admin' && route.view === aview && (route.view !== 'pluginadmin' || route.pluginId === pendingToolAdmin)
  }
  const activeFrontEntryId = (frontEntryId && frontLegalEntries.find(entry => entry.id === frontEntryId && frontRouteMatches(entry))?.id) || frontLegalEntries.find(frontRouteMatches)?.id || null
  const activeAdminEntryId = (adminEntryId && adminLegalEntries.find(entry => entry.id === adminEntryId && adminRouteMatches(entry))?.id) || adminLegalEntries.find(adminRouteMatches)?.id || null
  const activeFrontEntry = activeFrontEntryId ? frontLegalEntries.find(entry => entry.id === activeFrontEntryId) : undefined
  const activeAdminEntry = activeAdminEntryId ? adminLegalEntries.find(entry => entry.id === activeAdminEntryId) : undefined
  const workspaceModes = workspaceModeEntries(frontEntries, shell('nav.conversationMode'))
  const activeWorkspaceMode = workspaceModes.find(mode=>mode.entry.id===activeFrontEntryId)
  const workspaceModeOwner = JSON.stringify([account?.tenant_id,account?.id,getToken(),activeFrontEntryId])
  const workspaceEpochRef=useRef({owner:workspaceModeOwner})
  if(workspaceEpochRef.current.owner!==workspaceModeOwner)workspaceEpochRef.current={owner:workspaceModeOwner}
  const workspaceEpoch=workspaceEpochRef.current
  const [workspacePhase,setWorkspacePhase] = useState<{epoch:object;phase:'loading'|'ready'|'unavailable'} | null>(null)
  const workspaceModePhase = workspacePhase?.epoch===workspaceEpoch?workspacePhase.phase:'loading'
  const workspaceModeOwnsSidebar = mode==='front' && (workspaceOwnsSidebar(activeWorkspaceMode?.entry) || fview==='lib')
  const workspaceReturnMode = workspaceModes.find(mode=>mode.kind==='conversation')
  const workspaceModeList = JSON.stringify(workspaceModes.map(mode=>({entry_id:mode.entry.id,label:mode.label,kind:mode.kind})))
  const workspaceInitialContext = useMemo(()=>activeWorkspaceMode?.kind==='plugin'
    ? {...restoredPluginContext.current,workspace_mode:{api_version:1,active_entry_id:activeFrontEntryId,modes:JSON.parse(workspaceModeList)}}
    : restoredPluginContext.current,[activeFrontEntryId,workspaceModeList,workspaceEpoch,restoredPluginContext.current])

  const activeFrontRoute = activeFrontEntry ? navigationRoute(activeFrontEntry) : null
  const activeAdminRoute = activeAdminEntry ? navigationRoute(activeAdminEntry) : null
  const configurationEntry = adminLegalEntries.find(entry => navigationRoute(entry)?.view === 'cfg')
  const configurationMenu = adminLegalEntries.find(entry => entry.id === 'menu-settings')
  const configurationMenuRoute = configurationMenu ? navigationRoute(configurationMenu) : null
  const configurationVisible = adminEntries.some(entry => entry.id === configurationEntry?.id)
  const adminSidebarEntries = configurationVisible ? adminEntries.filter(entry => entry.id !== configurationMenu?.id) : adminEntries
  const systemConfigurationActive = activeAdminEntry?.id === configurationMenu?.id && !!configurationMenu
  const systemConfigurationPanel = <PluginsAdminView initialTab={systemConfigurationActive ? 'menu' : configurationTab} settingsAllowed={!!configurationEntry} onDirtyChange={pluginLeave.setDirty}
    menuPanel={configurationMenuRoute?.view === 'pluginadmin' ? onDirty => <HostedPluginSurface pluginId={configurationMenuRoute.pluginId || ''} view="admin" embedded headingProvided titleHint="菜单管理" onDirtyChange={onDirty}/> : undefined}/>
  const canSwitchAdmin = Boolean(navigationSnapshot?.config.showSwitch !== false && canAccessAdmin() && adminEntries.length)
  const selectNavigationEntry = (entry: VisibleNavigationEntry, section?: string | null) => {
    const sideEntries = entry.side === 'front' ? frontLegalEntries : adminLegalEntries
    const authorized = sideEntries.find(candidate => candidate.id === entry.id)
    const route = authorized && navigationRoute(authorized)
    if (!authorized || !route || (isMobile && route.side === 'front' && resolveAppMobileRoute(route.view) !== route.view)) return
    if (section === undefined && mode === 'admin' && authorized.id === activeAdminEntryId && route.side === 'admin' &&
        (route.view === 'tenant' || route.view === 'authorization')) {
      setShowNav(false)
      return
    }
    void pluginLeave.leave(() => {
      setFullProfessionalPluginFront(null)
      if (route.side === 'front') {
        setDialogueTarget(route.view==='kb'?{tab:'memory'}:null)
        setFrontEntryId(authorized.id); setPendingFrontPlugin(route.view === 'plugin' ? route.pluginId || null : null)
        setPendingTaskId(null); setPluginPage(null); restoredPluginContext.current=undefined; setFrontToolLocation({tool:null,resourceId:null}); setFview(route.view); setModeRaw('front')
      } else {
        setPluginPage(section ?? null); restoredPluginContext.current=undefined; setAdminEntryId(authorized.id); setPendingToolAdmin(route.pluginId || null); setAviewRaw(route.view); setModeRaw('admin')
      }
      setAssetNavOpen(false); setShowNav(false)
    })
  }
  useEffect(() => {
    const openBoard = () => {
      const target = frontLegalEntries.find(entry => isMobile ? navigationRoute(entry)?.view === 'chat' : entry.id === 'board')
      if (!target) { setOperationError('当前账号没有可用的工作台入口。'); return }
      setOperationError('')
      selectNavigationEntry(target)
    }
    const navigate = (event: Event) => { if ((event as CustomEvent).detail === 'board') openBoard() }
    window.addEventListener('dsh:open-board', openBoard)
    window.addEventListener('dsh:navigate', navigate)
    return () => { window.removeEventListener('dsh:open-board', openBoard); window.removeEventListener('dsh:navigate', navigate) }
  }, [frontLegalEntries, isMobile, selectNavigationEntry])
  useEffect(() => {
    const openModelSettings = () => {
      setConfigurationTab('apikey')
      const entry = adminLegalEntries.find(item => navigationRoute(item)?.view === 'cfg')
      if (entry) selectNavigationEntry(entry)
    }
    window.addEventListener('dsh:open-model-settings', openModelSettings)
    return () => window.removeEventListener('dsh:open-model-settings', openModelSettings)
  }, [adminLegalEntries, selectNavigationEntry])
  const returnFromShare = () => {
    const params = new URLSearchParams(window.location.search)
    params.delete('share')
    window.history.replaceState(window.history.state, '', `${window.location.pathname}${params.toString() ? `?${params}` : ''}${window.location.hash}`)
    const previous = shareReturnRef.current
    const savedFront = previous?.frontEntryId ? frontLegalEntries.find(entry => entry.id === previous.frontEntryId) : undefined
    const validFront = savedFront && navigationRoute(savedFront)?.side === 'front' ? savedFront : defaultNavigationEntry(navigationSnapshot!, 'front', account?.permissions || [])
    const frontRoute = validFront ? navigationRoute(validFront) : null
    const savedAdmin = previous?.adminEntryId ? adminLegalEntries.find(entry => entry.id === previous.adminEntryId) : undefined
    const validAdmin = savedAdmin && navigationRoute(savedAdmin)?.side === 'admin' ? savedAdmin : defaultNavigationEntry(navigationSnapshot!, 'admin', account?.permissions || [])
    const adminRoute = validAdmin ? navigationRoute(validAdmin) : null
    setFview(frontRoute?.side === 'front' ? frontRoute.view : 'chat')
    setFrontEntryId(validFront?.id || null)
    setPendingFrontPlugin(frontRoute?.side === 'front' && frontRoute.view === 'plugin' ? frontRoute.pluginId || null : null)
    setAviewRaw(adminRoute?.side === 'admin' ? adminRoute.view : 'tenant')
    setAdminEntryId(validAdmin?.id || null)
    setPendingToolAdmin(adminRoute?.side === 'admin' && adminRoute.view === 'pluginadmin' ? adminRoute.pluginId || null : null)
    setShareId(null)
    setModeRaw(previous?.mode === 'admin' && !isMobile && canAccessAdmin() && Boolean(validAdmin) ? 'admin' : 'front')
    shareReturnRef.current = null
  }
  const returnFromFile = () => {
    const params = new URLSearchParams(window.location.search)
    params.delete('file')
    window.history.replaceState(window.history.state, '', `${window.location.pathname}${params.toString() ? `?${params}` : ''}${window.location.hash}`)
    const previous = fileReturnRef.current
    const savedFront = previous?.frontEntryId ? frontLegalEntries.find(entry => entry.id === previous.frontEntryId) : undefined
    const validFront = savedFront && navigationRoute(savedFront)?.side === 'front' ? savedFront : defaultNavigationEntry(navigationSnapshot!, 'front', account?.permissions || [])
    const frontRoute = validFront ? navigationRoute(validFront) : null
    const savedAdmin = previous?.adminEntryId ? adminLegalEntries.find(entry => entry.id === previous.adminEntryId) : undefined
    const validAdmin = savedAdmin && navigationRoute(savedAdmin)?.side === 'admin' ? savedAdmin : defaultNavigationEntry(navigationSnapshot!, 'admin', account?.permissions || [])
    const adminRoute = validAdmin ? navigationRoute(validAdmin) : null
    setFview(frontRoute?.side === 'front' ? frontRoute.view : 'chat')
    setFrontEntryId(validFront?.id || null)
    setPendingFrontPlugin(frontRoute?.side === 'front' && frontRoute.view === 'plugin' ? frontRoute.pluginId || null : null)
    setAviewRaw(adminRoute?.side === 'admin' ? adminRoute.view : 'tenant')
    setAdminEntryId(validAdmin?.id || null)
    setPendingToolAdmin(adminRoute?.side === 'admin' && adminRoute.view === 'pluginadmin' ? adminRoute.pluginId || null : null)
    setCurrentConvId(previous?.hasSavedLocation ? previous.currentConvId : null)
    setPendingProjectId(previous?.hasSavedLocation ? previous.pendingProjectId : null)
    setPendingResourceId(previous?.hasSavedLocation ? previous.pendingResourceId : null)
    setPendingCapabilityId(previous?.hasSavedLocation ? previous.pendingCapabilityId : null)
    setPendingTaskId(previous?.hasSavedLocation ? previous.pendingTaskId : null)
    setPendingTool(previous?.pendingTaskId ? 'auto' : null)
    setDeepLinkConvId(previous?.hasSavedLocation ? previous.deepLinkConvId : null)
    restoredSelectionRef.current = Boolean(previous?.hasSavedLocation)
    autoSelectedRef.current = Boolean(previous?.hasSavedLocation)
    setFileId(null)
    setModeRaw(previous?.mode === 'admin' && !isMobile && canAccessAdmin() && Boolean(validAdmin) ? 'admin' : 'front')
    fileReturnRef.current = null
  }

  const [theme, saveTheme, themeError] = useScopedUiPreference(account, 'theme')
  const [fontSize] = useScopedUiPreference(account, 'font_size')
  const [chatColor] = useScopedUiPreference(account, 'chat_color')
  useEffect(() => { applyReadingPreferences(document.documentElement,fontSize,chatColor) },[fontSize,chatColor])
  const [frontActionError, setFrontActionError] = useState('')
  useEffect(() => {
    applyUiTheme(document.documentElement, theme)
  }, [theme])
  const [cmdOpen, setCmdOpen] = useState<boolean|null>(null)
  const [prompt, setPrompt] = useState<PromptState | null>(null)
  const [promptError, setPromptError] = useState('')
  const [promptBusy, setPromptBusy] = useState(false)
  useEffect(() => { setPromptError('') }, [prompt?.title, prompt?.value])
  const submitPrompt = async () => {
    if (!prompt || promptBusy) return
    setPromptBusy(true)
    setPromptError('')
    try {
      await prompt.submit(prompt.value)
      setPrompt(null)
    } catch (error) {
      setPromptError(error instanceof Error ? error.message : '保存失败，请重试。')
    } finally {
      setPromptBusy(false)
    }
  }
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setCmdOpen((v) => !v) }
      else if (e.key === '/' && !['INPUT', 'TEXTAREA', 'SELECT'].includes((e.target as HTMLElement).tagName)) { e.preventDefault(); setCmdOpen(true) }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
  const runCommand = (id: string) => {
    if(id==='kb'){window.dispatchEvent(new CustomEvent('dsh:dialogue-management',{detail:{tab:'memory'}}));return}
    if (id === 'new') { newChat(); return }
    if (id === 'theme') { saveTheme(theme === 'light' ? 'dark' : 'light'); return }
    const entry = frontLegalEntries.find(item => navigationRoute(item)?.view === id)
    if (entry) selectNavigationEntry(entry)
  }

  const isCurrentShellRequest = (token: string, accountKey: string, generation: number) =>
    !!token && authRestoreRef.current === 'ready' && authGeneration.current === generation &&
    getToken() === token && conversationDraftOwnerKey(account) === accountKey && conversationDraftOwnerKey(getAccount()) === accountKey

  const refreshConversations = async (background = false): Promise<Conv[]> => {
    const token = getToken(), accountKey = conversationDraftOwnerKey(account)
    const generation = authGeneration.current
    // Polls must not invalidate a slower read; explicit post-write refreshes still supersede it.
    if (background && conversationPendingGeneration.current === generation) return conversationsRef.current
    const request = ++conversationRequestSequence.current
    const isCurrent = () => request === conversationRequestSequence.current && isCurrentShellRequest(token, accountKey, generation)
    if (!token || !account || conversationDraftOwnerKey(getAccount()) !== accountKey) return conversationsRef.current
    conversationPendingGeneration.current = generation
    try {
      const rows = await jfetch('/api/v1/conversations', { headers: { Authorization: `Bearer ${token}` }, cache: 'no-store' })
      if (!Array.isArray(rows)) throw new Error('会话列表无效')
      if (!isCurrent()) return conversationsRef.current
      const list = rows as Conv[]
      setConversations(list)
      const acknowledged = acknowledgedConversation.current
      const pendingId = acknowledged?.owner === accountKey && acknowledged.generation === generation ? acknowledged.id : null
      if (pendingId && list.some(row => row.id === pendingId)) acknowledgedConversation.current = null
      const restoredSelection = restoredSelectionRef.current
      restoredSelectionRef.current = false
      // A stream/create acknowledgement can arrive before the list includes it.
      setCurrentConvId(id => id && id !== pendingId && !list.some(c => c.id === id && (!restoredSelection || !c.archived)) ? null : id)
      return list
    } catch { return conversationsRef.current }
    finally { if (request === conversationRequestSequence.current) conversationPendingGeneration.current = null }
  }
  const refreshFullProfessionalBinding = async (conversationId: string, expected: ProfessionalDialogueBinding): Promise<ProfessionalDialogueBinding> => {
    const token = getToken(), owner = conversationDraftOwnerKey(getAccount()), generation = authGeneration.current
    const value = await jfetch(`/api/v1/conversations/${encodeURIComponent(conversationId)}?status_only=true`, {cache:'no-store',signal:new AbortController().signal})
    if (!isCurrentShellRequest(token, owner, generation)) throw new Error('账号已变化，请重新打开专业会话。')
    const {refreshedProfessionalBinding} = await import('./professional-shell')
    return refreshedProfessionalBinding(value?.conversation ? [value.conversation] : [], professionalProfiles, conversationId, expected)
  }
  const refreshProjects = async (background = false) => {
    const token = getToken(), accountKey = conversationDraftOwnerKey(account)
    const generation = authGeneration.current
    if (background && projectPendingGeneration.current === generation) return
    const request = ++projectRequestSequence.current
    const isCurrent = () => request === projectRequestSequence.current && isCurrentShellRequest(token, accountKey, generation)
    if (!token || !account || conversationDraftOwnerKey(getAccount()) !== accountKey) return
    projectPendingGeneration.current = generation
    setProjectsLoading(true)
    try {
      const rows = await jfetch('/api/v1/projects', { headers: { Authorization: `Bearer ${token}` }, cache: 'no-store' })
      if (!Array.isArray(rows)) throw new Error('项目列表无效')
      if (!isCurrent()) return
      setProjects(rows as Project[])
      setProjectListReadyFor(generation)
      setProjectsError('')
    } catch (error) {
      if (isCurrent()) setProjectsError(`项目列表读取失败，已保留上次数据。${error instanceof Error ? ` ${error.message}` : ''}`)
    } finally {
      if (request === projectRequestSequence.current) projectPendingGeneration.current = null
      if (isCurrent()) setProjectsLoading(false)
    }
  }
  // 实时状态：ChatView 运行中/结束时本地更新侧栏状态（避免整表刷新打断拖拽排序）
  const setConvStatus = (id: string, status: string) => {
    setConversations((cs) => cs.map((c) => c.id === id ? { ...c, status } : c))
  }
  // 标记已读：清除未读红点（本地乐观 + 后端落库）
  const markRead = async (id: string) => {
    const token = getToken(), owner = conversationDraftOwnerKey(getAccount()), generation = authGeneration.current
    const current = () => isCurrentShellRequest(token, owner, generation)
    setConversations(cs => cs.map(c => c.id === id ? { ...c, unread: false } : c))
    try {
      const result = await fetch(`/api/v1/conversations/${encodeURIComponent(id)}/read`, { method: 'POST', headers: { Authorization: `Bearer ${token}` } })
      if (!result.ok) throw new Error(await responseError(result, '已读状态保存失败'))
      if (current()) await refreshConversations()
    } catch (error) {
      if (current()) { setOperationError(error instanceof Error ? error.message : '已读状态保存失败'); void refreshConversations() }
    }
  }

  const pinConversation = async (id: string, pinned: boolean) => {
    const token = getToken(); setOperationError(''); setOperationNotice(null)
    try {
      await setConversationPinned(conversationRequestFor(token), id, pinned)
      if (getToken() !== token) return
      await refreshConversations()
    } catch (error) { if (getToken() === token) setOperationError(error instanceof Error ? error.message : '置顶状态更新失败') }
  }
  const markConversationUnread = async (id: string) => {
    const token = getToken(); setOperationError(''); setOperationNotice(null)
    try {
      await setConversationUnread(conversationRequestFor(token), id)
      if (getToken() !== token) return
      await refreshConversations()
      setOperationNotice({key: 'chat.markedUnread'})
    } catch (error) { if (getToken() === token) setOperationError(error instanceof Error ? error.message : '标为未读失败') }
  }
  const openConversationShare = (id: string) => { setOperationError(''); setOperationNotice(null); setShareDialogConvId(id) }
  useEffect(() => { if (account) { if (mode === 'front') void refreshConversations(); void refreshProjects() } }, [mode, account?.id, account?.tenant_id])
  useEffect(() => {
    if (mode !== 'front' || !account) return
    const refresh = () => { void refreshConversations(true); void refreshProjects(true) }
    const conversationTimer = window.setInterval(() => { void refreshConversations(true) }, 2500)
    const projectTimer = window.setInterval(() => { void refreshProjects(true) }, 15_000)
    window.addEventListener('focus', refresh)
    document.addEventListener('visibilitychange', refresh)
    return () => { window.clearInterval(conversationTimer); window.clearInterval(projectTimer); window.removeEventListener('focus', refresh); document.removeEventListener('visibilitychange', refresh) }
  }, [mode, account?.id, account?.tenant_id])

  // 默认打开最新会话：仅首次进入 front 自动选中一次；之后「新会话」保持空、由首条消息创建会话
  const autoSelectedRef = useRef(false)
  useEffect(() => {
    if (mode !== 'front') { autoSelectedRef.current = false; return }
    const latest = conversations.find(conversation => !conversation.archived)
    if (!autoSelectedRef.current && currentConvId === null && latest) {
      autoSelectedRef.current = true
      setCurrentConvId(latest.id)
    }
  }, [mode, currentConvId, conversations])

  const selectConv = (id: string) => { const project = conversations.find(row => row.id === id)?.project; if (project) { try { localStorage.setItem(scopedPreferenceKey('front','recent-project'),project) } catch { /* unavailable preference */ } } navigationGeneration.current += 1; setFullProfessionalPluginFront(null); setPendingProfessionalDraft(null); setCurrentConvId(id); setPendingProjectId(null); setFview('chat'); markRead(id) }
  useEffect(() => {
    const chat = (event: Event) => {
      const target = resolveConversationNavigationTarget((event as CustomEvent).detail, conversationsRef.current)
      if (target.kind === 'invalid' || target.kind === 'missing') {
        // A caller may open only a conversation visible to the current account.
        // Cancellation lets its existing UI report the stale/unavailable link
        // without replacing the current chat or its draft.
        event.preventDefault()
        return
      }
      setMode('front')
      navigationGeneration.current += 1
      if (target.kind === 'open') {
        selectConv(target.conversationId)
        return
      }
      setFullProfessionalPluginFront(null)
      setFview('chat')
    }
    let disposed = false, releaseRecovery: (() => void) | undefined
    void import('./recover').then(module => {
      if (!disposed) releaseRecovery = module.default(refreshConversations, async id => {
        const token = getToken(), owner = conversationDraftOwnerKey(getAccount())
        const authVersion = authGeneration.current, navigationVersion = navigationGeneration.current
        await pluginLeave.leave(() => {
          if (authRestoreRef.current !== 'ready' || getToken() !== token
              || conversationDraftOwnerKey(getAccount()) !== owner || authGeneration.current !== authVersion
              || navigationGeneration.current !== navigationVersion) return
          setModeRaw('front')
          selectConv(id)
        })
      }, navigationGeneration, mode)
    })
    window.addEventListener('dsh:open-chat', chat)
    return () => {
      window.removeEventListener('dsh:open-chat', chat)
      disposed = true; releaseRecovery?.()
    }
  }, [conversations, currentConvId, mode, account?.id, account?.tenant_id])
  const navigationGenerationAtRender = navigationGeneration.current
  const handleConversation = (id: string) => {
    // Do not let a late event from an old ChatView steal current navigation.
    if (navigationGeneration.current !== navigationGenerationAtRender) return
    if (id !== currentConvId) {
      navigationGeneration.current += 1
      acknowledgedConversation.current = {id, owner: conversationDraftOwnerKey(account), generation: authGeneration.current}
    }
    setCurrentConvId(id)
    setPendingProfessionalDraft(null)
  }
  const newChat = async (projectId?: string | null, projectRows = projects) => {
    setFullProfessionalPluginFront(null)
    setPendingProfessionalDraft(null)
    autoSelectedRef.current = true
    let recentProject: string | null = null
    try { recentProject = localStorage.getItem(scopedPreferenceKey('front', 'recent-project')) } catch { /* unavailable preference */ }
    const pid = resolveNewConversationProject(projectId, conversations.find((c) => c.id === currentConvId), pendingProjectId, projectRows, conversations, recentProject)
    if (!pid) {
      if (projectRows.length === 0) { requestProjectForNewSession(); return }
      setNewConversationError('chat.projectUnavailable')
      return
    }
    // resolveNewConversationProject only returns a project in this loaded catalog.
    if (!getToken() || !getAccount()) {
      setNewConversationError('chat.signInAgain')
      return
    }
    // A blank entry is a local project draft. The existing first-send stream
    // creates the durable conversation and transfers text/attachment references.
    navigationGeneration.current += 1
    setNewConversationPending(false)
    setNewConversationError('')
    setFrontActionError('')
    operationScope.current.generation += 1
    setOperationError(''); setOperationNotice(null)
    try { localStorage.setItem(scopedPreferenceKey('front', 'recent-project'), pid) } catch { /* unavailable preference */ }
    setDraftViewGeneration(version => version + 1)
    setCurrentConvId(null)
    setPendingProjectId(pid)
    setFview('chat')
  }

  useEffect(() => {
    const token = getToken(), owner = conversationDraftOwnerKey(account), generation = authGeneration.current
    let disposed = false, release: (() => void) | undefined
    void import('./hosted-conversation-draft-bridge').then(module => {
      if (!disposed) release = module.default({account, mode, projects, conversations, currentConvId, pendingProjectId,
        recentProjectKey: scopedPreferenceKey('front', 'recent-project'), isCurrent: () => isCurrentShellRequest(token, owner, generation), onOpen: newChat})
    })
    return () => { disposed = true; release?.() }
  }, [mode, account, projects, conversations, currentConvId, pendingProjectId])

  const newProfessionalChat = async (profileId: string, projectId: string) => {
    if (projectId && !projects.some(project => project.id === projectId)) throw new Error('所选项目已不可用，请刷新后重试')
    const profile = professionalProfiles.find(item => item.id === profileId)
    if (!profile) throw new Error('所选专业会话类型已不可用，请刷新后重试。')
    if (!getToken() || conversationDraftOwnerKey(getAccount()) !== conversationDraftOwnerKey(account)) throw new Error('账号已变化，请重新进入后重试。')
    navigationGeneration.current += 1
    autoSelectedRef.current = true
    setFullProfessionalPluginFront(null)
    setNewConversationPending(false); setNewConversationError(''); setFrontActionError('')
    setPendingProfessionalDraft(profile)
    setDraftViewGeneration(version => version + 1)
    setCurrentConvId(null); setPendingProjectId(projectId || null); setFview('chat')
  }
  const createProfessionalConversation = async (profileId: string, projectId: string, open = true): Promise<Conv | undefined> => {
    if (projectId && !projects.some(project => project.id === projectId)) throw new Error('所选项目已不可用，请刷新后重试')
    setFullProfessionalPluginFront(null)
    const profile = professionalProfiles.find(item => item.id === profileId)
    if (!profile) throw new Error('所选专业会话类型已不可用，请刷新后重试。')
    const payload = professionalConversationPayload(profile, projectId)
    const token = getToken(), liveAccount = getAccount(), accountKey = conversationDraftOwnerKey(account)
    const authVersion = authGeneration.current
    const navigationVersion = open ? ++navigationGeneration.current : navigationGeneration.current
    const request = ++professionalConversationRequestSequence.current
    const isCurrent = () => request === professionalConversationRequestSequence.current && isCurrentShellRequest(token, accountKey, authVersion)
    if (!token || !liveAccount || conversationDraftOwnerKey(liveAccount) !== accountKey) throw new Error('账号已变化，请重新进入后重试。')
    autoSelectedRef.current = true
    const response = await fetch('/api/v1/conversations', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify(payload),
    })
    const body = await response.json().catch(() => ({}))
    if (!isCurrent()) return
    if (!response.ok) throw new Error(typeof body?.detail === 'string' ? body.detail : '专业会话创建失败，请核对权限或插件状态。')
    const conv = body?.conversation || body
    if (typeof conv?.id !== 'string' || !isBoundProfessionalConversation(conv, profile, projectId)) {
      void refreshConversations()
      throw new Error('服务未返回所选专业类型和工作区的绑定回执；未打开普通会话作为替代。')
    }
    try { const { initializeConversationChoices } = await import('./conversation-execution-modes'); await initializeConversationChoices(jfetch, conv.id, liveAccount, isCurrent) }
    catch (error) { if (isCurrent()) setFrontActionError(`会话已创建，选择偏好未全部沿用：${error instanceof Error ? error.message : '请核对选择'}`) }
    if (!isCurrent()) return
    setConversations(rows => [conv, ...rows.filter(row => row.id !== conv.id)])
    void refreshConversations()
    if (!open) { void refreshProjects(); return conv }
    if (navigationGeneration.current !== navigationVersion) return conv
    setCurrentConvId(conv.id); setPendingProjectId(null); setFview('chat')
    markRead(conv.id)
    void refreshProjects()
    setPendingProfessionalDraft(null)
    return conv
  }
  const hostedCreateDialog = <Suspense fallback={null}><HostedProfessionalCreateBridge
    key={`${account?.tenant_id}:${account?.id}`} profiles={professionalProfiles} projects={projects}
    onCreate={async (profileId, projectId, isCurrent) => {
      let proceed = false
      await pluginLeave.leave(() => { proceed = true })
      if (!proceed) throw new Error('已取消离开，原草稿已保留。')
      if (!isCurrent()) throw new Error('原页面已变化，请重新进入后新建。')
      setModeRaw('front')
      await createProfessionalConversation(profileId, projectId)
    }} /></Suspense>
  const renameConv = (id: string) => {
    const cur = conversations.find((c) => c.id === id)
    setPrompt({
      title: '重命名会话', titleKey: 'renameDialog',
      value: cur?.name || '',
      submit: async (v) => {
        if (v.trim() && v.trim() !== cur?.name) {
          const token = getToken(); setOperationError(''); setOperationNotice(null)
          try {
            const response = await conversationRequestFor(token)(`/api/v1/conversations/${encodeURIComponent(id)}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: v.trim() }) })
            const result = await response.json().catch(() => null) as { id?: string; name?: string; detail?: string } | null
            if (!response.ok) throw new Error(result?.detail || `HTTP ${response.status}`)
            if (result?.id !== id || result.name !== v.trim()) throw new Error('会话改名没有收到有效读回')
            if (getToken() !== token) return
            await refreshConversations()
            setOperationNotice({key: 'chat.renamed'})
          } catch (error) { if (getToken() === token) setOperationError(error instanceof Error ? error.message : '会话改名失败'); throw error }
        }
      },
    })
  }
  const forkConv = async (id: string) => {
    const token = getToken(); setOperationError(''); setOperationNotice(null)
    try {
      const response = await conversationRequestFor(token)(`/api/v1/conversations/${encodeURIComponent(id)}/fork`, { method: 'POST' })
      const result = await response.json().catch(() => null) as { id?: string; detail?: string } | null
      if (!response.ok) throw new Error(result?.detail || `HTTP ${response.status}`)
      if (typeof result?.id !== 'string' || !result.id || result.id === id) throw new Error('创建分支没有收到有效会话回执')
      if (getToken() !== token) return
      await refreshConversations()
      setOperationNotice({key: 'chat.forked'})
    } catch (error) { if (getToken() === token) setOperationError(error instanceof Error ? error.message : '创建聊天分支失败'); throw error }
  }
  const archiveConv = async (id: string, archived: boolean) => {
    const token = getToken(); setOperationError(''); setOperationNotice(null)
    try {
      const response = await conversationRequestFor(token)(`/api/v1/conversations/${encodeURIComponent(id)}/archive`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ archived }) })
      const result = await response.json().catch(() => null) as { id?: string; archived?: boolean; detail?: string } | null
      if (!response.ok) throw new Error(result?.detail || `HTTP ${response.status}`)
      if (result?.id !== id || result.archived !== archived) throw new Error('会话归档状态没有收到有效读回')
      if (getToken() !== token) return
      await refreshConversations()
      if (archived && currentConvId === id) { setCurrentConvId(null); setPendingProjectId(null); setFview('chat') }
      setOperationNotice({key: archived ? 'chat.archived' : 'chat.unarchived'})
    } catch (error) { if (getToken() === token) setOperationError(error instanceof Error ? error.message : '更新会话归档状态失败'); throw error }
  }
  const moveProjectConv = async (id: string, project: string | null) => {
    const token = getToken(); setOperationError(''); setOperationNotice(null)
    try {
      const response = await conversationRequestFor(token)(`/api/v1/conversations/${encodeURIComponent(id)}/move-to-project`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ project_id: project }) })
      const result = await response.json().catch(() => null) as { ok?: boolean; detail?: string } | null
      if (!response.ok) throw new Error(result?.detail || `HTTP ${response.status}`)
      if (result?.ok !== true) throw new Error('移动会话没有收到有效回执')
      if (getToken() !== token) return
      const rows = await refreshConversations()
      const moved = rows.find(conversation => conversation.id === id)
      if (!moved || (moved.project || null) !== project) throw new Error('会话项目归属没有收到一致读回')
      setOperationNotice({key: 'chat.moved'})
    } catch (error) { if (getToken() === token) setOperationError(error instanceof Error ? error.message : '移动会话失败'); throw error }
  }
  const createProject = async (name: string, description: string) => {
    const token = getToken(), accountKey = conversationDraftOwnerKey(getAccount()), generation = authGeneration.current
    if (!token || !getAccount()) throw new Error('登录状态已变化，请重新登录后再试。')
    const response = await fetch('/api/v1/projects', { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` }, body: JSON.stringify({ name, description }) })
    if (!response.ok) throw new Error(await responseError(response, '创建项目失败'))
    const created = await response.json() as Project
    if (!isCurrentShellRequest(token, accountKey, generation)) throw new Error('登录状态已变化，请重新操作。')
    if (!created?.id) throw new Error('创建项目未返回编号，请刷新后重试。')
    setProjects(rows => [created, ...rows.filter(row => row.id !== created.id)])
    void refreshProjects()
    return created
  }
  const [createProjectDialog,setCreateProjectDialog]=useState(false)
  const requestProjectForNewSession = () => setCreateProjectDialog(true)
  const createProjectAndChat = async (name:string, description:string) => {
    const created=await createProject(name,description)
    await newChat(created.id,[created,...projects.filter(row=>row.id!==created.id)])
  }

  const renameProject = (id: string) => {
    const cur = projects.find((p) => p.id === id)
    setPrompt({
      title: '项目改名', titleKey: 'renameProjectDialog',
      value: cur?.name || '',
      submit: async (v) => {
        if (v.trim() && v.trim() !== cur?.name) {
          const response = await fetch(`/api/v1/projects/${id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + getToken() }, body: JSON.stringify({ name: v.trim() }) })
          if (!response.ok) throw new Error(await responseError(response, shell('project.renameFailed')))
          refreshProjects()
        }
      },
    })
  }
  const deleteProject = async (id: string): Promise<boolean> => {
    const cur = projects.find((p) => p.id === id)
    const name = cur?.name || ''
    if (!(await confirm({
      title: projectActionMessage('deleteProject', {}, 'platform.mobile'),
      message: projectActionMessage('project.confirmRemove', {name}),
      danger: true, object: name,
    }))) return false
    const response = await fetch(`/api/v1/projects/${id}`, { method: 'DELETE' })
    if (!response.ok) throw new Error(await responseError(response, shared('deleteProjectFailed')))
    refreshProjects()
    refreshConversations()
    return true
  }

  const deleteConversation = async (id: string): Promise<{ ok: boolean; error?: string }> => {
    const conversation = conversations.find(item => item.id === id)
    if (!conversation) return { ok: false }
    const name = conversation.name || shared('unnamedChat')
    if (!(await confirm({
      title: projectActionMessage('deleteChat', {}, 'platform.mobile'),
      message: () => shell('project.confirmDeleteConversationRetained', {name}),
      danger: true, object: name,
    }))) return { ok: false }
    try {
      const response = await fetch(`/api/v1/conversations/${id}`, { method: 'DELETE', headers: { Authorization: 'Bearer ' + getToken() } })
      if (!response.ok) return { ok: false, error: await responseError(response, shared('deleteFailed')) }
      if (currentConvId === id) { setCurrentConvId(null); setPendingProjectId(conversation.project ?? null); setFview('chat') }
      refreshConversations()
      return { ok: true }
    } catch (error) {
      return { ok: false, error: error instanceof Error ? error.message : shared('deleteFailed') }
    }
  }
  const purgeProjectData = async (id: string) => {
    const cur = projects.find(project => project.id === id)
    if (!cur) return
    if (!(await confirm({
      title: projectActionMessage('project.purge'),
      message: projectActionMessage('project.confirmPurge', {name: cur.name}),
      danger: true, object: cur.name,
    }))) return
    const token = getToken(); setOperationError(''); setOperationNotice(null)
    const scopeGeneration = operationScope.current.generation
    const canShowNotice = () => getToken() === token && operationScope.current.generation === scopeGeneration
    try {
      const result = await purgeProject(conversationRequestFor(token), id)
      if (getToken() !== token) return
      await Promise.all([refreshProjects(), refreshConversations()])
      if (canShowNotice()) setOperationNotice(result.moved_conversations > 0 ? {key: 'chat.projectRemoved', params: {count: result.moved_conversations}} : {key: 'chat.projectRemovedEmpty'})
    } catch (error) {
      if (!canShowNotice()) return
      if (error instanceof ProjectPurgeReceiptError) setOperationError(shell('project.purgeReceipt'))
      else setOperationError(error instanceof Error ? error.message : shell('project.purgeFailed'))
    }
  }

  useEffect(() => {
    const restore = () => {
      if (!getToken() || authRestoreRef.current !== 'ready') return
      const target = window.location.pathname + window.location.search + window.location.hash
      const previous = shellUrlCurrent.current
      // The personal-space surface owns same-page directory history. Going
      // back to a different shell page still runs the normal leave checks.
      const location = readShellUrl(window.location.search)
      const owner = getAccount()
      if (target === previous && location?.mode === 'front' && location.fview === 'lib' &&
          owner && JSON.stringify(window.history.state?.dshOwner) === JSON.stringify([owner.tenant_id, owner.id]) &&
          window.history.state?.dshSpaceLocation?.version === 1) return
      let accepted = false
      void pluginLeave.leave(() => {
        accepted = true
        window.history.replaceState(window.history.state, '', target)
        shellUrlRestoring.current = true
        setFullProfessionalPluginFront(null)
        setNavigationReady(false)
        setAuthRetry(value => value + 1)
      }).then(() => { if (!accepted && previous) window.history.pushState(null, '', previous) })
    }
    window.addEventListener('popstate', restore)
    return () => window.removeEventListener('popstate', restore)
  }, [pluginLeave.leave])
  useEffect(() => {
    if (!navigationReady || !account || fview === 'share' || fview === 'file') return
    const value = { version:1 as const, mode, fview, aview, currentConvId, pendingProjectId, pendingResourceId, pendingCapabilityId, pendingToolAdmin, pendingTaskId, pendingFrontPlugin, frontEntryId:activeFrontEntryId, adminEntryId:activeAdminEntryId,
      pendingFrontTool:frontToolLocation.tool, pendingToolResourceId:frontToolLocation.resourceId, pluginPage }
    saveShellLocation(account, value)
    syncShellUrl(account, value, shellUrlRestoring.current ? 'replace' : 'push')
    shellUrlRestoring.current = false
    shellUrlCurrent.current = window.location.pathname + window.location.search + window.location.hash
  }, [navigationReady, account, mode, fview, aview, currentConvId, pendingProjectId, pendingResourceId, pendingCapabilityId, pendingToolAdmin, pendingTaskId, pendingFrontPlugin, activeFrontEntryId, activeAdminEntryId, frontToolLocation, pluginPage])


  const fullProfessionalPluginSurface = fullProfessionalPluginFront
    ? <HostedPluginSurface key={`professional-full:${fullProfessionalPluginFront.conversationId}:${fullProfessionalPluginFront.pluginId}`} pluginId={fullProfessionalPluginFront.pluginId} view="front" backLabel="返回原对话" titleHint="完整工作前台 · 同一专业会话" conversationId={fullProfessionalPluginFront.conversationId} professionalProfile={fullProfessionalPluginFront.professionalProfile} refreshProfessionalBinding={() => refreshFullProfessionalBinding(fullProfessionalPluginFront.conversationId, fullProfessionalPluginFront.professionalProfile)} onDirtyChange={pluginLeave.setDirty} onBack={() => setFullProfessionalPluginFront(null)} />
    : null

  if (identityInvalidated) return <section className="card" role="alert">
    <p>{shell('identity.invalidated')}</p>
    <button className="btn primary" onClick={() => window.location.reload()}>{shell('identity.reenter')}</button>
  </section>
  if (authRestore !== 'ready') return renderAuthRestoreStatus({
    failed:authRestore==='failed',error:navigationError,
    onRetry:()=>{setAuthRestore('checking');setAuthRetry(value=>value+1)},onLogout:logout,
  })
  const inModelSettings = mode === 'admin' && aview === 'cfg' && configurationTab === 'apikey'
  const modelSetupNotice = account && navigationReady && <ModelSetupNotice
    key={JSON.stringify([conversationDraftOwnerKey(account), inModelSettings])}
    mobile={isMobile} inSettings={inModelSettings}
    canManage={Boolean(configurationEntry && account.permissions?.some(permission =>
      permission === 'platform:admin' || permission === 'tenant:admin'))}
    onConfigure={() => window.dispatchEvent(new Event('dsh:open-model-settings'))}/>
  if (mode === 'entry') return <>
    {modelSetupNotice}
    {logoutWarning && <div className="asset-notice asset-error" role="status" aria-live="polite">{logoutWarning} <button className="btn sm" onClick={() => setLogoutWarning('')}>关闭</button></div>}
    <Entry onEnter={setMode} account={account} showAdmin={canSwitchAdmin} loginGeneration={authGeneration} onLogin={async () => { window.dispatchEvent(new Event('dsh:main-shell-styles')); setLogoutWarning(''); freshLoginPendingRef.current = true; authGeneration.current += 1; navigationSnapshotRef.current = null; setNavigationSnapshot(null); setNavigationError(''); setNavigationReady(false); setAuthRestore('checking'); setAuthRetry(value => value + 1) }} onLogout={logout} />
  </>

  const readReloadState = () => {
    const account = getAccount()
    const accountKey = conversationDraftOwnerKey(account)
    const snapshot = buildUpdateSnapshotRef.current
    const sameConversation = !!snapshot && snapshot.accountKey === accountKey && snapshot.conversationId === currentConvId
    const project = currentConvId
      ? conversations.find(conversation => conversation.id === currentConvId)?.project ?? null
      : pendingProjectId
    const matches = sameConversation && (currentConvId !== null || snapshot!.project === project)
    const needsSnapshot = (mode === 'front' && fview === 'chat') || currentConvId !== null || project !== null
    return { account, snapshot: matches ? snapshot : null, project,
      reason: buildUpdateBlockReason(matches ? buildUpdateActivityRef.current : IDLE_BUILD_UPDATE_ACTIVITY, !needsSnapshot || matches) }
  }
  const buildUpdateBlocker = availableBuild ? readReloadState().reason : null
  const reloadWithDraft = (): BuildUpdateFailure | null => {
    const {account: liveAccount, snapshot: liveSnapshot, project: liveProject, reason} = readReloadState()
    if (reason) return reason
    const snapshot = liveSnapshot || {
      text: readConversationDraft(liveAccount, currentConvId, liveProject),
      fileRefs: readConversationDraftFiles(liveAccount, currentConvId, liveProject),
    }
    if (persistConversationDraftForReload(liveAccount, currentConvId, liveProject, snapshot.text, snapshot.fileRefs)) {
      window.location.reload()
      return null
    }
    return 'persistFailed'
  }
  const buildUpdateReasonText = (reason: BuildUpdateFailure) => shell(`buildUpdate.reason.${reason}`)
  const reloadPageWithDraft = () => {
    const reason = reloadWithDraft()
    return reason ? buildUpdateReasonText(reason) : null
  }
  const applyBuildUpdate = () => {
    if (availableBuild) setBuildUpdateError(reloadWithDraft())
  }
  const buildUpdateNotice = availableBuild && availableBuild.buildId !== '' ? (
    <div className="asset-notice" role="status" aria-live="polite" style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
      <span>{shell('buildUpdate.available', { buildId: availableBuild.buildId.slice(0, 8) })}</span>
      <span className="muted">{buildUpdateBlocker ? buildUpdateReasonText(buildUpdateBlocker) : shell('buildUpdate.preserveDraft')}</span>
      <span style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>
        <button className="btn sm" onClick={() => { setBuildUpdateError(null); dismissAvailableBuild() }}>{shell('buildUpdate.later')}</button>
        <button className="btn primary sm" disabled={!!buildUpdateBlocker} onClick={applyBuildUpdate}>{shell('buildUpdate.update')}</button>
      </span>
      {buildUpdateError && <span className="asset-notice asset-error" role="alert" style={{ flexBasis: '100%', marginBottom: 0 }}>{buildUpdateReasonText(buildUpdateError)}</span>}
    </div>
  ) : null

  if (mode === 'front' && fview === 'share' && shareId) return <div className="readonly-share-standalone">
    <ReadonlyConversationSharePage key={`${account?.tenant_id || ''}:${account?.id || ''}`} shareId={shareId} onBack={returnFromShare} />
  </div>

  if (mode === 'front' && fview === 'file' && fileId) return <div className="readonly-share-standalone">
    {navigationReady && account ? <>
      <ReadonlyFilePage key={`${account.tenant_id}:${account.id}:${fileId}`} fileId={fileId} onBack={returnFromFile} onSessionExpired={logout} />
    </> : renderAuthRestoreStatus({onLogout:logout})}
  </div>

  let rememberedProject: string | null = null
  try { rememberedProject = localStorage.getItem(scopedPreferenceKey('front', 'recent-project')) } catch { /* unavailable preference */ }
  const professionalDraft = !currentConvId ? pendingProfessionalDraft : null
  const draftProfessionalBinding = professionalDraft ? {provider:professionalDraft.provider, profile_id:professionalDraft.id, label:professionalDraft.label, title_prefix:professionalDraft.title_prefix} : null
  const currentChat = currentConvId ? conversations.find(row => row.id === currentConvId) : undefined
  const chatBinding = currentChat?.professional_profile || draftProfessionalBinding
  const displayProfile = professionalDisplayProfile(chatBinding,
    professionalProfilesOwner.current === conversationDraftOwnerKey(account) ? professionalProfiles : [])
  const planTarget = professionalConversationPlanTarget(currentChat,
    account?.id && account.tenant_id ? conversationDraftOwnerKey(account) : '')
  const professionalPlan = planTarget ? (refreshKey: string | undefined) => <Suspense fallback={null}>
    <HostedPluginSurface key={planTarget.key} pluginId={planTarget.pluginId} conversationId={planTarget.conversationId}
      professionalProfile={planTarget.professionalProfile} conversationPlan conversationPlanRefreshKey={refreshKey} headingProvided />
  </Suspense> : undefined
  const professionalDefaultProject = professionalDraft ? hostedProfessionalDefaultProject([professionalDraft], projects) : null
  const currentChatProject = currentConvId ? currentChat?.project || null
    : professionalDraft ? pendingProjectId ?? professionalDefaultProject : resolveNewConversationProject(undefined, undefined, pendingProjectId, projects, conversations, rememberedProject)
  const draftProjectPending = !currentConvId && !professionalDraft && !!pendingProjectId && !currentChatProject && projectListReadyFor !== authGeneration.current
  const projectDraftGate = draftProjectPending ? { failed: Boolean(projectsError) && !projectsLoading, retry: () => { void refreshProjects() } } : undefined
  const selectChatProject = (projectId: string) => {
    if (!professionalDraft) { void newChat(projectId); return }
    // Keep the implicit default draft key when switching back to the profile's default.
    void newProfessionalChat(professionalDraft.id, projectId === professionalDefaultProject ? '' : projectId)
      .catch(error => setFrontActionError(error instanceof Error ? error.message : '项目切换失败'))
  }


  const returnFromSettings = () => {
    // 设置是浮层：关闭浮层即可，不切路由（Ben 2026-11-08）
    if (settingsOverlay) { setSettingsOverlay(null); return }
    const chatEntry = frontLegalEntries.find(entry => navigationRoute(entry)?.view === 'chat')
    if (chatEntry) selectNavigationEntry(chatEntry)
    else setMode('entry')
  }

  const newConversationErrorNotice = newConversationError && (
    <div className="asset-notice asset-error" role="alert">
      {shell('chat.newFailurePrefix')}{shell(newConversationError)}
      <button className="btn sm" disabled={newConversationPending} onClick={() => void newChat()}>
        {shell(newConversationPending ? 'chat.newRetrying' : 'chat.newRetry')}
      </button>
      <button className="btn sm" onClick={() => setNewConversationError('')}>{common('action.close')}</button>
    </div>
  )

  // 移动端复用前台真实视图和回调，避免只切换外观而未接入业务导航。
  if (isMobile && mode === 'front') {
    const mobileView = resolveAppMobileRoute(fview)
    const navigateMobile = (view: AppMobileRoute) => {
      navigationGeneration.current += 1
      setFullProfessionalPluginFront(null)
      setPendingTool(null)
      setPendingTaskId(null)
      setDialogueTarget(null)
      setFview(view)
      setMode('front')
    }
  const mobilePageContent = mobileView === 'chat'
      ? <ChatView key={draftViewGeneration} mobile conversationId={currentConvId} project={currentChatProject} projectName={currentChatProject ? (projects.find((p) => p.id === currentChatProject)?.name ?? null) : null} onNewInProject={selectChatProject} onCreateProject={requestProjectForNewSession} projectDraftGate={projectDraftGate} professionalPlan={professionalPlan} professionalProfile={chatBinding} displayProfile={displayProfile} draftScope={professionalDraft ? JSON.stringify(['professional',professionalDraft.provider,professionalDraft.id,pendingProjectId]) : undefined} onCreateProfessionalConversation={professionalDraft ? () => createProfessionalConversation(professionalDraft.id, pendingProjectId || '', false) : undefined} onConversation={handleConversation} onChanged={refreshConversations} onStatus={setConvStatus} onRead={markRead} conversations={conversations} projects={projects} onRestoreConv={(id) => archiveConv(id, false)} onBuildUpdateSnapshot={reportBuildUpdateSnapshot} />
      : mobileView === 'conversation-list'
        ? <ConversationListPage key={account ? `${account.tenant_id}:${account.id}` : 'anonymous'} accountKey={account ? `${account.tenant_id}:${account.id}` : 'anonymous'} categories={conversationCategories(navigationSnapshot?.config.list)} onSelect={selectConv} />
        : <RetryablePage key={`${account?.tenant_id}:${account?.id}`} onBack={returnFromSettings} onRetry={reloadPageWithDraft}><SettingsView mobile onLogout={logout} authGenerationRef={authGeneration} dialogueTarget={dialogueTarget} /></RetryablePage>
    const mobileContent = <>{createProjectDialog && <ProjectCreateDialog onClose={()=>setCreateProjectDialog(false)} onCreate={createProjectAndChat} />}{hostedCreateDialog}{modelSetupNotice}{buildUpdateNotice}{newConversationErrorNotice}{frontActionError && <div className="asset-notice asset-error" role="alert">{frontActionError}<button className="btn sm" onClick={() => setFrontActionError('')}>{common('action.close')}</button></div>}{fullProfessionalPluginSurface || mobilePageContent}</>
    return (
      <Suspense fallback={<PageLoadingState/>}>
        <MobileShell
          conversations={conversations} projects={projects} projectsLoading={projectsLoading} projectsError={projectsError} onRetryProjects={() => { void refreshProjects() }} newConversationPending={newConversationPending}
          currentId={currentConvId} pendingProjectId={pendingProjectId}
          professionalProfiles={professionalProfiles} onNewProfessional={newProfessionalChat} chatConfig={chatConfig}
          deepLinkConvId={deepLinkConvId} onDeepLinkConsumed={() => setDeepLinkConvId(null)}
          account={account} view={mobileView} content={mobileContent} publicHeaderSlots={<div id="global-notifications" tabIndex={-1} aria-label={shell('nav.globalNotifications')}><MobilePublicHeaderSlots account={account} /></div>}
          onNavigate={navigateMobile} onSelect={selectConv} onNew={newChat} onNewInProject={(id) => newChat(id)}
          onRename={renameConv} onFork={forkConv} onArchive={archiveConv} onMoveProject={moveProjectConv}
          onDeleteConversation={deleteConversation}
          onCreateProject={async (name, description) => { await createProject(name, description) }} onRenameProject={renameProject} onDeleteProject={deleteProject}
          navigationEntries={frontEntries} navigationGroups={frontGroups} activeNavigationEntryId={activeFrontEntryId} onSelectNavigationEntry={selectNavigationEntry}
          onPin={pinConversation} onUnread={markConversationUnread} onShare={openConversationShare} shareDialogConvId={shareDialogConvId} onCloseShareDialog={() => setShareDialogConvId(null)}
          operationError={operationError} operationFeedback={operationNotice && <ConversationOperationNotice message={shell(operationNotice.key, operationNotice.params)} floating />}
          prompt={prompt} setPrompt={setPrompt}
        />
        <Suspense fallback={null}><ShellOverlayHost view={mobileView} mobile /></Suspense>
      </Suspense>
    )
  }

  const legacyBoardProvider=frontLegalEntries.find(entry=>entry.id==='board')
  const dataProduct = null
  const sidebarFooter = <SidebarFooter mode={mode} dataProduct={dataProduct} onSwitch={setMode} account={account} themeError={themeError} onBack={() => setMode('entry')} onSettings={() => { const settingsEntry = frontLegalEntries.find(entry => navigationRoute(entry)?.view === 'set'); if (settingsEntry) selectNavigationEntry(settingsEntry) }} bottomEntries={mode === 'front' ? frontBottom : adminBottom} bottomConfig={navigationSnapshot?.config.bottom?.[mode] || {}} footerLayout={navigationSnapshot?.config.footerLayout || 'compact'} onNavigation={selectNavigationEntry} />
  const accountKey = account ? `${account.tenant_id}:${account.id}` : 'anonymous'

  return (
    <div className={`app-shell${mode === 'front' ? ` front-redesign${workspaceModeOwnsSidebar?' front-owned-workspace':''}` : ''}${isAssetPage ? ' asset-shell' : ''}${assetNavOpen ? ' asset-nav-open' : ''}${showNav ? ' show-nav' : ''}`}>
      {mode === 'front' && narrowDrawer && !showNav && !prompt && operationNotice && <ConversationOperationNotice message={shell(operationNotice.key, operationNotice.params)} floating />}

      {isAssetPage && assetNavOpen && <button className="asset-nav-backdrop" aria-label={shell('nav.menuClose')} onClick={() => setAssetNavOpen(false)}/>}
      {!isAssetPage && showNav && <div className="mobile-nav-backdrop" onClick={() => setShowNav(false)} />}
      {!isAssetPage && !workspaceModeOwnsSidebar && <button className="mobile-menu-btn" onClick={() => setShowNav(v => !v)} aria-label={shell(showNav ? 'nav.menuClose' : 'nav.menuOpen')} aria-expanded={showNav}><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M3 12h18M3 6h18M3 18h18"/></svg></button>}
      {mode === 'front' && <Suspense fallback={<div style={{width:64,flexShrink:0}} aria-label={shell('nav.mainLoading')}/>}><FrontPrimaryRail entries={frontEntries} settingsEntry={frontLegalEntries.find(entry => navigationRoute(entry)?.view === 'set')} activeId={activeFrontEntryId} account={account} onNavigate={selectNavigationEntry} onAdmin={canSwitchAdmin ? () => setMode('admin') : undefined} onOpenSettings={() => setSettingsOverlay({tab:'settings'})} notifications={<div id="global-notifications" tabIndex={-1} aria-label={shell('nav.globalNotifications')}><WorkbenchHeaderConsumer identity={account}/></div>}/></Suspense>}
      {mode === 'front'
        ? <FrontSidebar
            view={fview}
            footer={<>{(!narrowDrawer || showNav) && operationNotice && <ConversationOperationNotice message={shell(operationNotice.key, operationNotice.params)} />}<Suspense fallback={null}><FrontContextVersion key={accountKey}/></Suspense></>} conversations={conversations} currentId={currentConvId} pendingProjectId={pendingProjectId}
            onSelect={id => { selectConv(id); setShowNav(false) }} onNew={() => { void newChat(); setShowNav(false) }}
            onNewInProject={pid => { void newChat(pid); setShowNav(false) }} onRename={renameConv} onFork={forkConv}
            onArchive={archiveConv} onMoveProject={moveProjectConv} projects={projects} professionalProfiles={professionalProfiles}
            onDelete={async id => setFrontActionError((await deleteConversation(id)).error || '')}
            onNewProfessional={async (profileId, projectId) => { await newProfessionalChat(profileId, projectId); setShowNav(false) }}
            onCreateProject={async (name, description) => { await createProject(name, description) }} onRenameProject={renameProject} onDeleteProject={deleteProject}
            onPurgeProject={purgeProjectData} onPin={pinConversation} onUnread={markConversationUnread} onShare={openConversationShare}
            theme={theme} menuEntries={frontEntries} menuGroups={frontGroups} activeMenuId={activeFrontEntryId}
            workspaceModes={workspaceModes} activeWorkspaceModeId={activeWorkspaceMode?.entry.id || workspaceModes.find(mode=>mode.kind==='conversation')?.entry.id} workspaceHidden={workspaceModeOwnsSidebar}
            onMenuSelect={selectNavigationEntry} chatConfig={chatConfig} navConfig={frontNavConfig}
            toggleRequest={frontSidebarToggleRequest} onCollapsedChange={setFrontSidebarCollapsed}
          />
        : <AdminSidebar footer={sidebarFooter} entries={adminSidebarEntries} groups={adminGroups} activeId={systemConfigurationActive && configurationVisible ? configurationEntry?.id || activeAdminEntryId : activeAdminEntryId} onSelect={selectNavigationEntry} navConfig={adminNavConfig} />}
      <div className="main">
        {/* Ben 2026-11-09：顶部标题栏不重要。去掉「大标题 + 一行说明」，
            只保留必要功能控件（侧栏折叠、资产导航开关、对话页 portal 锚点），
            页头压成极窄工具条，内容区从顶到底成为完整独立区域。 */}
        {/* Ben 2026-11-09：前台整条页头去掉，内容区从窗口顶开始；
            对话/轨迹与右侧栏开关改由对话区右上角浮动控件提供。 */}
        <div className={`main-head${mode === 'front' ? ' front-head' : ''}${workspaceModeOwnsSidebar ? ' front-head-owned' : ''}${mode === 'front' && fview === 'chat' && !!currentConvId ? ' front-head-compact' : ''} front-head-minimal${mode === 'front' ? ' front-head-gone' : ''}`}>
          {/* Ben 2026-11-11：后台管理端不挂载用户消息提醒；消息铃铛仅前台使用。 */}
          {mode === 'front' ? <>
            {isAssetPage && <AssetNavToggle open={assetNavOpen} onToggle={() => setAssetNavOpen(value => !value)}/>}
            {!workspaceModeOwnsSidebar && frontCollapseAllowed && <button type="button" className="front-head-toggle" aria-label={shell(frontSidebarCollapsed ? 'nav.sidebarExpand' : 'nav.sidebarCollapse')} aria-expanded={!frontSidebarCollapsed} title={shell(frontSidebarCollapsed ? 'nav.sidebarExpand' : 'nav.sidebarCollapse')} onClick={() => setFrontSidebarToggleRequest(value => value + 1)}>
              <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2" fill="none" stroke="currentColor" strokeWidth="1.6"/><path d="M9 4v16" fill="none" stroke="currentColor" strokeWidth="1.6"/></svg>
            </button>}
            {/* Ben 2026-11-09：页头保持极窄工具条，但每页都显示小标题保证可辨识与四页统一。
                对话页显示会话名+ID；其余前台页显示页面名。 */}
            {fview === 'chat'
              ? currentConvId && <div className="front-head-text front-head-conv-only">
                  <span className="front-head-conv">{conversations.find(row => row.id === currentConvId)?.name || ''}</span>
                  <button type="button" className="conversation-short-id" title="复制完整会话 ID" onClick={() => { void copyText(currentConvId).then(ok => { setHeadIdNotice(ok ? '已复制' : '复制失败'); window.setTimeout(() => setHeadIdNotice(''), 1500) }) }}>{currentConvId.slice(0, 8)}</button>
                  {headIdNotice ? <span className="front-head-id-notice">{headIdNotice}</span> : null}
                </div>
              : <div className="front-head-text front-head-page-name">
                  <span className="front-head-page-title">{FT[fview] || activeFrontEntry?.label || ''}</span>
                </div>}
            {/* Ben 2026-11-08：对话页的「对话/轨迹」页签与右侧栏开关由 ChatView 通过 portal 渲染到这里。 */}
            <div id="chat-head-extras" className="front-head-extras" />
          </> : <>
            {isAssetPage && <AssetNavToggle open={assetNavOpen} onToggle={() => setAssetNavOpen(value => !value)}/>}
            <h1>{activeAdminEntry?.label || AT[aview]}</h1>
          </>}
        </div>
        <div className="main-body">
          {workspaceModeOwnsSidebar && workspaceModePhase!=='ready' && workspaceReturnMode && <nav aria-label={shell('nav.workspaceReturn')} style={{padding:'8px 12px'}}><button className="btn sm" type="button" onClick={()=>selectNavigationEntry(workspaceReturnMode.entry)}>{shell('nav.returnToWorkspace')}</button></nav>}
          {hostedCreateDialog}
          {modelSetupNotice}
          {buildUpdateNotice}
          {newConversationErrorNotice}
          {frontActionError && <div className="asset-notice asset-error" role="alert">{frontActionError}<button className="btn sm" onClick={() => setFrontActionError('')}>{common('action.close')}</button></div>}
          <Suspense fallback={<PageLoadingState/>}>{fullProfessionalPluginSurface
            ? fullProfessionalPluginSurface
            : <>
              {operationError && <ErrorBanner>{operationError}<button className="btn sm" aria-label={common('action.close')} onClick={() => setOperationError('')}>{common('action.close')}</button></ErrorBanner>}
              {mode === 'front'
                ? (!activeFrontRoute ? <Placeholder title={shell('nav.frontUnavailable')} detail={shell('nav.frontUnavailableDetail')} />
                  : fview === 'chat' ? <ChatView key={draftViewGeneration} conversationId={currentConvId} project={currentChatProject} projectName={currentChatProject ? (projects.find((p) => p.id === currentChatProject)?.name ?? null) : null} onNewInProject={selectChatProject} onCreateProject={requestProjectForNewSession} projectDraftGate={projectDraftGate} professionalPlan={professionalPlan} professionalProfile={chatBinding} displayProfile={displayProfile} draftScope={professionalDraft ? JSON.stringify(['professional',professionalDraft.provider,professionalDraft.id,pendingProjectId]) : undefined} onCreateProfessionalConversation={professionalDraft ? () => createProfessionalConversation(professionalDraft.id, pendingProjectId || '', false) : undefined} onConversation={handleConversation} onChanged={refreshConversations} onStatus={setConvStatus} onRead={markRead} conversations={conversations} projects={projects} onRestoreConv={(id) => archiveConv(id, false)} onBuildUpdateSnapshot={reportBuildUpdateSnapshot} />
                  : fview === 'conversation-list' ? <ConversationListPage key={accountKey} accountKey={accountKey} categories={conversationCategories(navigationSnapshot?.config.list)} onSelect={selectConv} />
                  : fview === 'plugin' && activeFrontRoute.view === 'plugin' ? <HostedPluginSurface key={activeFrontRoute.pluginId} pluginId={activeFrontRoute.pluginId || ''} view="front" embedded initialContext={workspaceInitialContext} publicContextChange={{page:setPluginPage,tool:setFrontToolLocation,task:setPendingTaskId,
                    workspace:activeWorkspaceMode?.kind==='plugin',phase:phase=>setWorkspacePhase({epoch:workspaceEpoch,phase}),
                    select:id=>{const target=selectWorkspaceMode(frontEntries,id);if(target)selectNavigationEntry(target)}}} onDirtyChange={pluginLeave.setDirty} />
              : fview === 'cap' ? <CapabilityView />
              : fview === 'res' ? <ResourceView />
              : fview === 'board' ? (legacyBoardProvider?.binding.kind==='hosted-plugin'?<HostedPluginSurface pluginId={legacyBoardProvider.binding.plugin_id} initialContext={legacyBoardContext} view="front" onContextChange={value=>{setPendingTool(typeof value.front_key==='string'?value.front_key:null);setPendingToolResourceId(typeof value.tool_id==='string'?value.tool_id:null);setPendingTaskId(typeof value.task_id==='string'?value.task_id:null)}}/>:<AssetEmpty>当前入口不可用，请从有效导航选择。</AssetEmpty>)
              : fview === 'kb' ? <RetryablePage key={accountKey} onBack={returnFromSettings} onRetry={reloadPageWithDraft}><SettingsView authGenerationRef={authGeneration} dialogueTarget={dialogueTarget}
                onOpenPersonalSpace={frontLegalEntries.some(entry=>navigationRoute(entry)?.view==='lib')?()=>{const entry=frontLegalEntries.find(entry=>navigationRoute(entry)?.view==='lib');if(entry)selectNavigationEntry(entry)}:undefined}/></RetryablePage>
              : fview === 'lib' ? <LibraryView onOpenStorageManagement={!isMobile && canAccessAdmin() && configurationEntry ? () => { setConfigurationTab('storage'); selectNavigationEntry(configurationEntry) } : undefined}/>
              : <Placeholder title={activeFrontEntry?.label || FT[fview]} />)
            : (!activeAdminRoute ? <Placeholder title="当前管理入口不可用" />
              : aview === 'ops' ? <OpsDataView />
              : aview === 'tenant' || aview === 'authorization' ? <IamWorkspace page={aview} section={pluginPage}
                  platformDirectory={platformDirectory} draftGuard={pluginLeave} onSection={setPluginPage} onNavigate={(page,section) => {
                    const destination = adminLegalEntries.find(entry => navigationRoute(entry)?.view === page)
                    if (destination) selectNavigationEntry(destination, section)
                  }}/>
              : aview === 'host' ? <HostOverviewView onDirtyChange={pluginLeave.setDirty} />
              : systemConfigurationActive ? systemConfigurationPanel
              : aview === 'pluginadmin' && activeAdminRoute.view === 'pluginadmin' ? <HostedPluginSurface key={activeAdminRoute.pluginId} pluginId={activeAdminRoute.pluginId || ''} view="admin" embedded titleHint={activeAdminEntry?.label} initialContext={restoredPluginContext.current} onContextChange={value=>{if(typeof value.page==='string' && /^[a-z][a-z0-9-]{0,63}$/.test(value.page))setPluginPage(value.page)}} onDirtyChange={pluginLeave.setDirty} />
              : aview === 'acap' ? <CapabilityEditor onDirtyChange={pluginLeave.setDirty} capId={pendingCapabilityId || ''} onBack={() => setAview('host')} />
              : aview === 'ares' ? <ResourceDetailView onDirtyChange={pluginLeave.setDirty} resourceId={pendingResourceId || ''} onBack={() => setAview('host')} />
              : aview === 'tooladmin' ? <ToolAdminView onDirtyChange={pluginLeave.setDirty} frontKey={pendingToolAdmin || ''} onBack={() => setAview('host')} />
              : aview === 'pub' ? <PublishView />
              : aview === 'devledger' ? <Placeholder title="旧问题入口已并入Bug 台，请从后台菜单进入" />
              : aview === 'memory' ? <Placeholder title="旧版记忆管理已封存" />
              : aview === 'cfg' ? systemConfigurationPanel
              : <Placeholder title={activeAdminEntry?.label || AT[aview]} />)}
            </>}</Suspense>
        </div>
      </div>
      {mode === 'front' && <Suspense fallback={null}><ShellOverlayHost view={fview} /></Suspense>}
      {shareDialogConvId && <Suspense fallback={null}><ConversationShareDialog key={`${accountKey}:${shareDialogConvId}`} conversationId={shareDialogConvId} onClose={() => setShareDialogConvId(null)} /></Suspense>}
      {settingsOverlay && <Suspense fallback={null}><SettingsOverlayHost onClose={() => setSettingsOverlay(null)} initialTab={settingsOverlay.tab} accountKey={accountKey} authGenerationRef={authGeneration} onOpenPersonalSpace={frontLegalEntries.some(entry=>navigationRoute(entry)?.view==='lib')?()=>{const entry=frontLegalEntries.find(entry=>navigationRoute(entry)?.view==='lib');if(entry){setSettingsOverlay(null);selectNavigationEntry(entry)}}:undefined}/></Suspense>}
      {cmdOpen!==null&&<Suspense fallback={null}><CommandPalette open={cmdOpen} onClose={() => setCmdOpen(false)} onRun={runCommand}/></Suspense>}
      {createProjectDialog && <ProjectCreateDialog onClose={()=>setCreateProjectDialog(false)} onCreate={createProjectAndChat} />}
      {prompt && (
        <div className="modal" onClick={() => setPrompt(null)}>
          <div className="modal-box" style={{ width: 380 }} onClick={(e) => e.stopPropagation()}>
            <h3>{prompt.title}</h3>
            <label>名称 <input value={prompt.value} disabled={promptBusy} onChange={(e) => { setPrompt({ ...prompt, value: e.target.value }); setPromptError('') }} autoFocus onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); void submitPrompt() } if (e.key === 'Escape' && !promptBusy) setPrompt(null) }} /></label>
            {promptError && <div className="asset-notice asset-error" role="alert">{promptError}</div>}
            <div className="btns"><button className="btn" disabled={promptBusy} onClick={() => setPrompt(null)}>取消</button><button className="btn primary" disabled={promptBusy || !prompt.value.trim()} onClick={() => void submitPrompt()}>{promptBusy ? '保存中…' : '确定'}</button></div>
          </div>
        </div>
      )}
    </div>
  )
}

const CapabilityView = lazy(() => import('./views').then(module => ({default: module.CapabilityView})))

const ChatView = lazy(() => import('./views').then(module => ({default: module.ChatView})))

const ResourceView = lazy(() => import('./views').then(module => ({default: module.ResourceView})))

const LibraryView = lazy(() => import('./library-view').then(module => ({default: module.LibraryView})))


const SettingsView = lazy(() => import('./settings-view').then(module => ({default: module.SettingsView})))
const SettingsOverlayHost = lazy(() => import('./settings-view').then(module => ({default: module.SettingsOverlayHost})))


const CapabilityEditor = lazy(() => import('./admin').then(module => ({default: module.CapabilityEditor})))



const HostOverviewView = lazy(() => import('./admin').then(module => ({default: module.HostOverviewView})))


const OpsDataView = lazy(() => import('./admin').then(module => ({default: module.OpsDataView})))

const PluginsAdminView = lazy(() => import('./admin').then(module => ({default: module.PluginsAdminView})))

const PublishView = lazy(() => import('./admin').then(module => ({default: module.PublishView})))

const ResourceDetailView = lazy(() => import('./admin').then(module => ({default: module.ResourceDetailView})))


const ToolAdminView = lazy(() => import('./admin').then(module => ({default: module.ToolAdminView})))


