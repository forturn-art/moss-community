// 移动端壳：保持聊天为首页，用侧栏承载项目会话、消息入口和个人设置。
import { useEffect, useMemo, useRef, useState } from 'react'
import {localizationHost} from './localization/browser'
import {useMobileMessages} from './localization/useMobileMessages'
import { BRAND_NAME, BrandLogo } from './BrandLogo'
import { FrontReleaseNotes } from './version'
import type { AuthAccount } from './auth'
import { AssetIcon } from './asset-ui'
import { navigationRoute, type NavigationGroup, type VisibleNavigationEntry } from './navigation-contract'
import { ConversationShareDialog } from './readonly-share'
import { NewConversationChoices, ProfessionalConversationEntry } from './professional-conversation-picker'
import type { ProfessionalDialogueBinding, ProfessionalDialogueProfile } from './professional-dialogue-ui'
import {
  groupMobileConversations,
  MOBILE_PROJECT_CONVERSATIONS_PER_PAGE,
  mobileProjectConversationPage,
  nextMobileProjectVisibleCount,
  mobileCollapsedProjectsStorageKey,
  type MobileRoute,
  type MobileConversation,
} from './mobile-navigation'

interface Conv extends MobileConversation {
  status: string
  pinned?: boolean
  turn_busy?: boolean
  professional_profile?: ProfessionalDialogueBinding | null
}
interface Project { id: string; name: string; description: string; created_at: string; professional_profiles?: Array<{profile_id: string; provider: string; marker?: string; is_default?: boolean}> }
type MobileShellRoute = MobileRoute | 'conversation-list'
function isMobileShellRoute(view: string): view is MobileShellRoute { return view === 'chat' || view === 'set' || view === 'conversation-list' }
type DeleteConversationResult = { ok: boolean; error?: string }
type MenuTarget = { type: 'project' | 'conversation'; id: string } | { type: 'move'; id: string } | null
export interface PromptState { title: string; titleKey?: string; value: string; submit: (v: string) => void | Promise<void> }

// 移动端自用精简图标，避免从 App.tsx 反向引入造成循环依赖。
function Icon({ name, className = 'ic' }: { name: string; className?: string }) {
  const p: Record<string, React.ReactNode> = {
    menu: <path d="M4 6h16M4 12h16M4 18h16" />,
    close: <path d="m6 6 12 12M18 6 6 18" />,
    plus: <path d="M12 5v14M5 12h14" />,
    search: (<><circle cx="11" cy="11" r="8" /><path d="m21 21-4.3-4.3" /></>),
    more: (<><circle cx="12" cy="5" r="1.6" /><circle cx="12" cy="12" r="1.6" /><circle cx="12" cy="19" r="1.6" /></>),
    chevron: <path d="m9 18 6-6-6-6" />,
    folder: <path d="M3 7V5a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z" />,
    workbench: (<><rect x="3" y="3" width="7" height="7" rx="1" /><rect x="14" y="3" width="7" height="7" rx="1" /><rect x="3" y="14" width="7" height="7" rx="1" /><rect x="14" y="14" width="7" height="7" rx="1" /></>),
    message: (<><path d="M20 11.5a7.5 7.5 0 0 1-7.5 7.5H5l1.6-3.2A7.5 7.5 0 1 1 20 11.5Z" /><path d="M8 11h8M8 14h5" /></>),
    settings: (<><circle cx="12" cy="12" r="3" /><path d="m19.4 15 .1.1a1.7 1.7 0 1 1-2.4 2.4l-.1-.1a1.7 1.7 0 0 0-2.9 1.2v.2a1.7 1.7 0 1 1-3.4 0v-.2a1.7 1.7 0 0 0-2.9-1.2l-.1.1a1.7 1.7 0 1 1-2.4-2.4l.1-.1a1.7 1.7 0 0 0-1.2-2.9H4a1.7 1.7 0 1 1 0-3.4h.2a1.7 1.7 0 0 0 1.2-2.9l-.1-.1a1.7 1.7 0 1 1 2.4-2.4l.1.1a1.7 1.7 0 0 0 2.9-1.2V2.9a1.7 1.7 0 1 1 3.4 0v.2a1.7 1.7 0 0 0 2.9 1.2l.1-.1a1.7 1.7 0 1 1 2.4 2.4l-.1.1a1.7 1.7 0 0 0 1.2 2.9h.2a1.7 1.7 0 1 1 0 3.4h-.2a1.7 1.7 0 0 0-1.2 2.9Z" /></>),
    archive: (<><rect x="2" y="3" width="20" height="5" rx="1" /><path d="M4 8v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8M10 12h4" /></>),
    edit: (<><path d="M12 20h9" /><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z" /></>),
    branch: (<><line x1="6" y1="3" x2="6" y2="15" /><circle cx="18" cy="6" r="3" /><circle cx="6" cy="18" r="3" /><path d="M18 9a9 9 0 0 1-9 9" /></>),
    trash: (<><path d="M3 6h18M8 6V4h8v2M6 6l1 15h10l1-15M10 10v7M14 10v7" /></>),
    pin: (<><path d="m16 3 5 5-4 1-4 4-1 6-2-2-2 2 1-6-4-4-1-4 5 5" /><path d="m5 19 4-4" /></>),
    share: (<><circle cx="18" cy="5" r="3" /><circle cx="6" cy="12" r="3" /><circle cx="18" cy="19" r="3" /><path d="m8.7 10.7 6.6-4.4M8.7 13.3l6.6 4.4" /></>),
    unread: (<><circle cx="12" cy="12" r="9" /><path d="M12 7v5M12 16h.01" /></>),
  }
  return <svg className={className} width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{p[name]}</svg>
}

type DisplayFailure = {key:string} | {message:string}

function displayFailure(reason:unknown,key:string):DisplayFailure {
  return reason instanceof Error ? {message:reason.message} : {key}
}

function failureMessage(failure:DisplayFailure|null,text:ReturnType<typeof useMobileMessages>) {
  return failure ? 'key' in failure ? text(failure.key) : failure.message : ''
}

function PromptSheet({ prompt, setPrompt }: { prompt: PromptState; setPrompt: React.Dispatch<React.SetStateAction<PromptState | null>> }) {
  const text = useMobileMessages()
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<DisplayFailure|null>(null)
  const message = failureMessage(error,text)
  const title = prompt.titleKey ? text(prompt.titleKey) : prompt.title
  const submit = async () => {
    const value = prompt.value.trim()
    if (!value || saving) return
    setSaving(true)
    setError(null)
    try {
      await prompt.submit(value)
      setPrompt(null)
    } catch (reason) {
      setError(displayFailure(reason,'saveFailed'))
    } finally {
      setSaving(false)
    }
  }
  return (
    <div className="mobile-sheet-backdrop" onClick={() => !saving && setPrompt(null)}>
      <div className="mobile-sheet mobile-prompt-sheet" onClick={(event) => event.stopPropagation()} role="dialog" aria-modal="true" aria-label={title}>
        <div className="mobile-prompt-title">{title}</div>
        <input
          className="mobile-prompt-input"
          value={prompt.value}
          onChange={(event) => setPrompt(current => current ? { ...current, value: event.target.value } : current)}
          autoFocus
          placeholder={text('namePlaceholder')}
          onKeyDown={(event) => { if (event.key === 'Enter' && !event.nativeEvent.isComposing) void submit() }}
        />
        {message && <div className="mobile-prompt-error" role="alert">{message}</div>}
        <div className="mobile-prompt-actions">
          <button className="mpa-cancel" disabled={saving} onClick={() => setPrompt(null)}>{text('cancel')}</button>
          <button className="mpa-ok" disabled={saving || !prompt.value.trim()} onClick={() => void submit()}>{text(saving ? 'saving' : 'confirm')}</button>
        </div>
      </div>
    </div>
  )
}

export default function MobileShell(props: {
  chatConfig?: Record<string, unknown>
  conversations: Conv[]
  projects: Project[]
  projectsLoading?: boolean
  projectsError?: string
  onRetryProjects?: () => void
  newConversationPending?: boolean
  currentId: string | null
  pendingProjectId: string | null
  deepLinkConvId?: string | null
  onDeepLinkConsumed?: () => void
  account: AuthAccount | null
  view: MobileShellRoute
  content: React.ReactNode
  publicHeaderSlots?: React.ReactNode
  onNavigate: (view: MobileShellRoute) => void
  onSelect: (id: string) => void
  onNew: (projectId?: string | null) => void | Promise<void>
  onNewInProject: (projectId: string) => void | Promise<void>
  professionalProfiles: ProfessionalDialogueProfile[]
  onNewProfessional: (profileId: string, projectId: string) => Promise<void>
  onRename: (id: string) => void
  onFork: (id: string) => void | Promise<void>
  onArchive: (id: string, archived: boolean) => void | Promise<void>
  onMoveProject: (id: string, projectId: string | null) => void | Promise<void>
  onDeleteConversation: (id: string) => Promise<DeleteConversationResult>
  onCreateProject: (name: string, description: string) => void | Promise<void>
  onRenameProject: (id: string) => void
  onDeleteProject: (id: string) => Promise<boolean>
  navigationEntries?: VisibleNavigationEntry[]
  navigationGroups?: NavigationGroup[]
  activeNavigationEntryId?: string | null
  onSelectNavigationEntry?: (entry: VisibleNavigationEntry) => void
  onPin?: (id: string, pinned: boolean) => void | Promise<void>
  onUnread?: (id: string) => void | Promise<void>
  onShare?: (id: string) => void
  shareDialogConvId?: string | null
  onCloseShareDialog?: () => void
  operationError?: string
  operationFeedback?: React.ReactNode
  prompt: PromptState | null
  setPrompt: React.Dispatch<React.SetStateAction<PromptState | null>>
}) {
  const {
    conversations, projects, projectsLoading, projectsError, onRetryProjects, newConversationPending = false,
    currentId, pendingProjectId, deepLinkConvId, onDeepLinkConsumed,
    account, view, content, publicHeaderSlots, onNavigate, onSelect, onNew, onNewInProject,
    professionalProfiles, onNewProfessional,
    onRename, onFork, onArchive, onMoveProject, onDeleteConversation,
    onCreateProject, onRenameProject, onDeleteProject, prompt, setPrompt,
    navigationEntries = [], navigationGroups = [], activeNavigationEntryId = null, onSelectNavigationEntry,
    onPin, onUnread, onShare, shareDialogConvId = null, onCloseShareDialog = () => {}, operationError = '', operationFeedback,
  } = props
  const text = useMobileMessages()
  const locale = localizationHost.client.getLocale().effective_locale
  const numberFormatter = useMemo(()=>new Intl.NumberFormat(locale),[locale])
  const relativeFormatter = useMemo(()=>new Intl.RelativeTimeFormat(locale),[locale])
  const dateFormatter = useMemo(()=>new Intl.DateTimeFormat(locale),[locale])
  const relativeTime = (value?:string|null) => {
    if (!value) return ''
    const timestamp = Date.parse(value)
    if (!Number.isFinite(timestamp)) return ''
    const minutes = Math.floor((Date.now()-timestamp)/60000)
    if (minutes < 1) return text('justNow')
    if (minutes < 60) return relativeFormatter.format(-minutes,'minute')
    const hours = Math.floor(minutes/60)
    if (hours < 24) return relativeFormatter.format(-hours,'hour')
    return dateFormatter.format(timestamp)
  }
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [newTypeMenuOpen, setNewTypeMenuOpen] = useState(false)
  const [newTypeMenuProjectId, setNewTypeMenuProjectId] = useState<string | undefined>(undefined)
  const [menuTarget, setMenuTarget] = useState<MenuTarget>(null)
  const [searchOpen, setSearchOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [archivedOpen, setArchivedOpen] = useState(false)
  const [legacyOpen, setLegacyOpen] = useState(true)
  const [actionError, setActionError] = useState<DisplayFailure|null>(null)
  const actionMessage = failureMessage(actionError,text)
  const [visibleProjectCounts, setVisibleProjectCounts] = useState<Record<string, number>>({})
  const consumedDeepLinkRef = useRef<string | null>(null)
  const collapseStorageKey = mobileCollapsedProjectsStorageKey(account)
  const readCollapsedProjects = (key: string) => {
    try {
      const stored = JSON.parse(localStorage.getItem(key) || '[]')
      return new Set(Array.isArray(stored) ? stored.filter((id): id is string => typeof id === 'string') : [])
    } catch { return new Set<string>() }
  }
  const [collapsedProjects, setCollapsedProjects] = useState<Set<string>>(() => {
    return readCollapsedProjects(collapseStorageKey)
  })
  const [loadedCollapseKey, setLoadedCollapseKey] = useState(collapseStorageKey)

  useEffect(() => {
    if (loadedCollapseKey === collapseStorageKey) return
    setCollapsedProjects(readCollapsedProjects(collapseStorageKey))
    setLoadedCollapseKey(collapseStorageKey)
  }, [collapseStorageKey, loadedCollapseKey])
  useEffect(() => {
    if (loadedCollapseKey !== collapseStorageKey) return
    try { localStorage.setItem(collapseStorageKey, JSON.stringify([...collapsedProjects])) } catch { /* local display preference only */ }
  }, [collapseStorageKey, collapsedProjects, loadedCollapseKey])
  useEffect(() => {
    if (!deepLinkConvId || consumedDeepLinkRef.current === deepLinkConvId) return
    consumedDeepLinkRef.current = deepLinkConvId
    onNavigate('chat')
    onSelect(deepLinkConvId)
    onDeepLinkConsumed?.()
  }, [deepLinkConvId])

  const { byProject, recent } = groupMobileConversations(conversations, projects)
  const matchesQuery = (conversation: Conv) => !query.trim() || conversation.name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())
  const archivedConversations = conversations
    .filter(conversation => conversation.archived && matchesQuery(conversation))
    .sort((a, b) => String(b.updated_at || b.created_at || '').localeCompare(String(a.updated_at || a.created_at || '')))
  const current = conversations.find(conversation => conversation.id === currentId)
  useEffect(() => {
    if (!current?.project) {
      if (current) setLegacyOpen(true)
      return
    }
    const projectId = current.project
    setCollapsedProjects(previous => { if (!previous.has(projectId)) return previous; const next = new Set(previous); next.delete(projectId); return next })
    const position = (byProject.get(projectId) || []).findIndex(row => row.id === currentId)
    setVisibleProjectCounts(previous => (previous[projectId] || MOBILE_PROJECT_CONVERSATIONS_PER_PAGE) > position ? previous : { ...previous, [projectId]: position + 1 })
  }, [currentId, current?.project])
  const supportedNavigationEntries = navigationEntries.filter(entry => {
    const route = navigationRoute(entry)
    return entry.side === 'front' && route?.side === 'front' && isMobileShellRoute(route.view)
  })
  const selectedConversation = menuTarget?.type === 'conversation' || menuTarget?.type === 'move'
    ? conversations.find(conversation => conversation.id === menuTarget.id) : undefined
  const selectedProject = menuTarget?.type === 'project'
    ? projects.find(project => project.id === menuTarget.id) : undefined
  const titleByView: Record<MobileShellRoute, string> = { chat: BRAND_NAME, set: text('settings'), 'conversation-list': text('allChats') }

  const closeDrawer = () => setDrawerOpen(false)
  const navigate = (target: MobileShellRoute) => {
    setMenuTarget(null)
    closeDrawer()
    onNavigate(target)
  }
  const startChat = (projectId?: string | null) => {
    setMenuTarget(null)
    closeDrawer()
    onNavigate('chat')
    void onNew(projectId)
  }
  const startProjectChat = (projectId: string) => {
    setMenuTarget(null)
    closeDrawer()
    onNavigate('chat')
    void onNewInProject(projectId)
  }
  const openConversation = (id: string) => {
    setMenuTarget(null)
    closeDrawer()
    onNavigate('chat')
    onSelect(id)
  }
  const toggleProject = (projectId: string) => setCollapsedProjects(previous => {
    const next = new Set(previous)
    if (next.has(projectId)) next.delete(projectId)
    else next.add(projectId)
    return next
  })
  const createProject = () => setPrompt({
    title: '', titleKey: 'newProject', value: '',
    submit: (value) => value.trim() ? onCreateProject(value.trim(), '') : undefined,
  })
  const revealMoreProjectChats = (projectId: string, total: number) => setVisibleProjectCounts(previous => ({
    ...previous,
    [projectId]: nextMobileProjectVisibleCount(previous[projectId] ?? MOBILE_PROJECT_CONVERSATIONS_PER_PAGE, total),
  }))
  const showProjectChats = (projectId: string) => setVisibleProjectCounts(previous => ({ ...previous, [projectId]: MOBILE_PROJECT_CONVERSATIONS_PER_PAGE }))

  const newTypeProjectId = newTypeMenuProjectId
  const titleForConversation = (conversation: Conv) => conversation.name || text('unnamedChat')
  const shortcutRows = (items: Conv[]) => items.map(conversation => <div className={`mobile-conversation-row${currentId === conversation.id ? ' is-current' : ''}`} key={conversation.id}>
    <button className="mobile-conversation-open" onClick={() => openConversation(conversation.id)} title={titleForConversation(conversation)}><span className="mobile-conversation-name">{titleForConversation(conversation)}</span></button>
    <button className="mobile-conversation-more" onClick={() => setMenuTarget({ type: 'conversation', id: conversation.id })} aria-label={text('chatActionsFor',{name:titleForConversation(conversation)})} title={text('chatActions')}><Icon name="more" /></button>
  </div>)
  const pinnedConversations = conversations.filter(c => c.pinned && !c.archived && matchesQuery(c))
  const legacyConversations = conversations.filter(c => !c.project && !c.archived && matchesQuery(c))

  const openNewTypeMenu = (projectId?: string) => {
    setNewTypeMenuProjectId(projectId)
    setNewTypeMenuOpen(true)
  }
  const closeNewTypeMenu = () => {
    setNewTypeMenuOpen(false)
    setNewTypeMenuProjectId(undefined)
  }
  const beginProjectChat = (projectId: string) => startProjectChat(projectId)
  const deleteConversation = async (id: string) => {
    const conversation = conversations.find(item => item.id === id)
    if (!conversation) { setMenuTarget(null); return }
    if (conversation.turn_busy) { setActionError({key:'busy'}); return }
    setActionError(null)
    let result: DeleteConversationResult
    try { result = await onDeleteConversation(id) } catch (reason) {
      setActionError(displayFailure(reason,'deleteFailed'))
      return
    }
    if (!result.ok) {
      if (result.error) setActionError({message:result.error})
      return
    }
    setMenuTarget(null)
    if (id === currentId && conversation.project) {
      setCollapsedProjects(previous => {
        const next = new Set(previous)
        next.delete(conversation.project!)
        return next
      })
      onNavigate('chat')
      setDrawerOpen(true)
    } else if (id === currentId) {
      onNavigate('chat')
      setDrawerOpen(false)
    }
  }
  const archiveConversation = async (id: string, archived: boolean) => {
    const conversation = conversations.find(item => item.id === id)
    if (conversation?.turn_busy) { setActionError({key:'busy'}); return }
    const wasCurrent = id === currentId
    setActionError(null)
    try { await onArchive(id, archived) } catch (reason) {
      setActionError(displayFailure(reason,'archiveFailed'))
      return
    }
    setMenuTarget(null)
    if (wasCurrent && archived) {
      onNavigate('chat')
      setDrawerOpen(true)
    }
  }
  const moveConversation = async (id: string, projectId: string | null) => {
    const conversation = conversations.find(item => item.id === id)
    if (conversation?.turn_busy) { setActionError({key:'busy'}); return }
    setActionError(null)
    try {
      await onMoveProject(id, projectId)
      setMenuTarget(null)
    } catch (reason) {
      setActionError(displayFailure(reason,'moveFailed'))
    }
  }
  const deleteProject = async (id: string) => {
    setActionError(null)
    try {
      if (await onDeleteProject(id)) setMenuTarget(null)
    } catch (reason) {
      setActionError(displayFailure(reason,'deleteProjectFailed'))
    }
  }
  const forkConversation = async (id: string) => {
    const conversation = conversations.find(item => item.id === id)
    if (conversation?.turn_busy) { setActionError({key:'busy'}); return }
    setActionError(null)
    try {
      await onFork(id)
      setMenuTarget(null)
    } catch (reason) {
      setActionError(displayFailure(reason,'forkFailed'))
    }
  }

  return (
    <div className="mobile-shell mobile-app-shell" style={{ '--chat-title-font-size': `${Math.max(12, Math.min(18, Number(props.chatConfig?.fontSize) || 13))}px`, '--chat-secondary-font-size': `${Math.max(12, Math.min(18, Number(props.chatConfig?.fontSize) || 13) - 1)}px` } as React.CSSProperties}>
      <header className="mobile-app-topbar">
        {view === 'chat' ? <button className="mobile-topbar-action" onClick={() => setDrawerOpen(true)} aria-label={text('openDrawer')} aria-expanded={drawerOpen}>
          <Icon name="menu" />
        </button> : <button className="mobile-topbar-action" onClick={() => navigate('chat')} aria-label={text('backToChat')}>
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m14 5-7 7 7 7" /></svg>
        </button>}
        {view === 'chat' ? (
          <div className="mobile-app-brand"><span>{titleByView[view]}</span>{(current?.project || pendingProjectId) && <small>{projects.find(project => project.id === (current?.project || pendingProjectId))?.name || text('projectChat')}</small>}</div>
        ) : <div className="mobile-app-title">{titleByView[view]}</div>}
        {view === 'chat' ? (
          <button className="mobile-topbar-action" onClick={() => startChat()} aria-label={text('newChat')} title={text(newConversationPending ? 'creatingChat' : 'newChatTitle')} disabled={newConversationPending}><Icon name="edit" /></button>
        ) : <span className="mobile-topbar-spacer" aria-hidden="true" />}
      </header>

      {newTypeMenuOpen && <div className="mobile-sheet-backdrop" onClick={closeNewTypeMenu}>
        <div className="mobile-sheet mobile-new-conversation-sheet" role="dialog" aria-modal="true" aria-label={text('professionalChat')} onClick={event => event.stopPropagation()}>
          <div className="mobile-sheet-title">{text('professionalChat')}</div>
          <NewConversationChoices profiles={professionalProfiles} projects={projects} suggestedProjectId={newTypeProjectId}
            onClose={closeNewTypeMenu}
            onCreate={async (profileId, projectId) => { await onNewProfessional(profileId, projectId); closeDrawer(); onNavigate('chat') }} />
          <button className="sheet-cancel" onClick={closeNewTypeMenu}>{text('cancel')}</button>
        </div>
      </div>}

      {view === 'chat'
        ? <main className="mobile-chat-body mobile-app-content">{content}</main>
        : <main className={`mobile-page-body mobile-app-content${view === 'set' ? ' mobile-page-body--settings' : ''}`}>{content}</main>}

      {drawerOpen && <div className="mobile-drawer-backdrop" onClick={closeDrawer} aria-hidden="true" />}
      <aside className={`mobile-drawer${drawerOpen ? ' is-open' : ''}`} aria-label={text('moreNavigation')} aria-hidden={!drawerOpen}>
        <div className="mobile-drawer-head">
          <div className="mobile-drawer-brand"><BrandLogo height={22} /></div>
          <button className="mobile-drawer-close" onClick={closeDrawer} aria-label={text('closeDrawer')}><Icon name="close" /></button>
        </div>
        <nav className="mobile-drawer-scroll" aria-label={text('drawerNav')}>
          {supportedNavigationEntries.length > 0 && <section className="mobile-nav-section mobile-configured-navigation" aria-label={text('configuredNav')}>
            {navigationGroups.flatMap(group => {
              const entries = supportedNavigationEntries.filter(entry => entry.group === group.id)
              if (!entries.length) return []
              return [<div key={`configured-group:${group.id}`} className="mobile-nav-section-head"><span>{group.label}</span></div>, ...entries.map(entry => (
                <button type="button" key={entry.id} className={`mobile-nav-entry mobile-configured-entry${activeNavigationEntryId === entry.id ? ' is-active' : ''}`} aria-current={activeNavigationEntryId === entry.id ? 'page' : undefined} onClick={() => {
                  const route = navigationRoute(entry)
                  if (!route || route.side !== 'front' || !isMobileShellRoute(route.view)) return
                  setMenuTarget(null); closeDrawer(); onSelectNavigationEntry?.(entry)
                }}>
                  <AssetIcon name={entry.icon} variant="inline" /><span>{entry.label}</span>
                </button>
              ))]
            })}
            {supportedNavigationEntries.filter(entry => !navigationGroups.some(group => group.id === entry.group)).map(entry => (
              <button type="button" key={entry.id} className={`mobile-nav-entry mobile-configured-entry${activeNavigationEntryId === entry.id ? ' is-active' : ''}`} aria-current={activeNavigationEntryId === entry.id ? 'page' : undefined} onClick={() => {
                const route = navigationRoute(entry)
                if (!route || route.side !== 'front' || !isMobileShellRoute(route.view)) return
                setMenuTarget(null); closeDrawer(); onSelectNavigationEntry?.(entry)
              }}><AssetIcon name={entry.icon} variant="inline" /><span>{entry.label}</span></button>
            ))}
          </section>}
          <button className="mobile-nav-entry mobile-new-chat" onClick={() => startChat()} disabled={newConversationPending}><Icon name="plus" /><span>{text(newConversationPending ? 'creatingChat' : 'newChat')}</span></button>
          <ProfessionalConversationEntry profiles={professionalProfiles} projects={projects} currentProjectId={current?.project || pendingProjectId}
            className="mobile-nav-entry mobile-professional-entry" actionLabel={text('professionalChat')} onChoose={projectId=>openNewTypeMenu(projectId||undefined)}
            onCreate={async(profileId,projectId)=>{await onNewProfessional(profileId,projectId);closeDrawer();onNavigate('chat')}} />

          {pinnedConversations.length > 0 && <section className="mobile-nav-section" aria-label={text('pinnedChats')}><div className="mobile-nav-section-head"><span>{text('pinned')}</span></div>{shortcutRows(pinnedConversations)}</section>}
          <section className="mobile-nav-section mobile-project-section" aria-label={text('projects')}>
            <div className="mobile-nav-section-head">
              <span>{text('projects')}</span>
              <button className="mobile-section-action" onClick={createProject} aria-label={text('newProject')} title={text('newProject')}><Icon name="plus" /></button>
            </div>
            {projectsLoading && <div className="mobile-nav-empty" role="status">{text('loadingProjects')}</div>}
            {projectsError && <div className="mobile-project-load-error" role="alert"><span>{projectsError}</span><button type="button" onClick={onRetryProjects}>{text('retry')}</button></div>}
            {projects.map(project => {
              const items = (byProject.get(project.id) || []).filter(matchesQuery)
              const collapsed = collapsedProjects.has(project.id)
              const visibleCount = visibleProjectCounts[project.id] ?? MOBILE_PROJECT_CONVERSATIONS_PER_PAGE
              const visible = mobileProjectConversationPage(items, visibleCount)
              return (
                <div className="mobile-project-group" key={project.id}>
                  <div className="mobile-project-row">
                    <button className="mobile-project-toggle" onClick={() => toggleProject(project.id)} aria-expanded={!collapsed} title={project.name}>
                      <Icon name="chevron" className={`mobile-project-chevron${collapsed ? '' : ' is-open'}`} />
                      <Icon name="folder" className="mobile-project-icon" />
                      <span className="mobile-project-name">{project.name}</span>
                    </button>
                    <button className="mobile-project-action" onClick={() => beginProjectChat(project.id)} aria-label={text('newInProject',{name:project.name})} title={text('newProjectChat')} disabled={newConversationPending}><Icon name="plus" /></button>
                    <button className="mobile-project-action" onClick={() => setMenuTarget({ type: 'project', id: project.id })} aria-label={text('projectActionsFor',{name:project.name})} title={text('projectActions')}><Icon name="more" /></button>
                  </div>
                  {!collapsed && <div className="mobile-project-conversations">
                    {visible.map(conversation => (
                      <div className={`mobile-conversation-row${currentId === conversation.id ? ' is-current' : ''}`} key={conversation.id}>
                        <button className="mobile-conversation-open" onClick={() => openConversation(conversation.id)} title={titleForConversation(conversation)}>
                          <span className="mobile-conversation-name">{titleForConversation(conversation)}</span>
                          {conversation.professional_profile && <span className="mobile-conversation-kind">{text('professional')}</span>}
                        </button>
                        <button className="mobile-conversation-more" onClick={() => setMenuTarget({ type: 'conversation', id: conversation.id })} aria-label={text('chatActionsFor',{name:titleForConversation(conversation)})} title={text('chatActions')}><Icon name="more" /></button>
                      </div>
                    ))}
                    {items.length > MOBILE_PROJECT_CONVERSATIONS_PER_PAGE && (visibleCount < items.length
                      ? <button className="mobile-more-conversations" onClick={() => revealMoreProjectChats(project.id, items.length)}>{text('moreChats',{n:numberFormatter.format(items.length - visibleCount)})}</button>
                      : visibleCount > MOBILE_PROJECT_CONVERSATIONS_PER_PAGE && <button className="mobile-more-conversations" onClick={() => showProjectChats(project.id)}>{text('fewerChats')}</button>)}
                  </div>}
                </div>
              )
            })}
          </section>

          {props.chatConfig?.recent !== true && legacyConversations.length > 0 && <section className="mobile-nav-section" aria-label={text('legacyChats')}>
            <details open={legacyOpen} onToggle={event => setLegacyOpen(event.currentTarget.open)}>
              <summary className="mobile-nav-section-head"><span>{text('legacyCount',{n:numberFormatter.format(legacyConversations.length)})}</span><span aria-hidden="true">{legacyOpen ? '▾' : '▸'}</span></summary>
              {shortcutRows(legacyConversations)}
            </details>
          </section>}
          {props.chatConfig?.recent === true && <section className="mobile-nav-section mobile-recent-section" aria-label={text('recentChats')}>
            <div className="mobile-nav-section-head">
              <span>{text('recentHeading')}</span>
              <button className="mobile-section-action" onClick={() => { setSearchOpen(value => !value); setQuery('') }} aria-label={text(searchOpen ? 'closeSearch' : 'search')} title={text('search')}><Icon name="search" /></button>
            </div>
            {searchOpen && <label className="mobile-sidebar-search"><Icon name="search" /><input value={query} onChange={event => setQuery(event.target.value)} placeholder={text('search')} inputMode="search" enterKeyHint="search" autoFocus /></label>}
            {recent.filter(matchesQuery).map(conversation => (
              <div className={`mobile-conversation-row${currentId === conversation.id ? ' is-current' : ''}`} key={conversation.id}>
                <button className="mobile-conversation-open" onClick={() => openConversation(conversation.id)} title={titleForConversation(conversation)}>
                  <span className="mobile-conversation-name">{titleForConversation(conversation)}</span>
                  {conversation.professional_profile && <span className="mobile-conversation-kind">{text('professional')}</span>}
                  {conversation.project && !projects.some(project => project.id === conversation.project) && <span className="mobile-conversation-kind">{text('projectChat')}</span>}
                  <span className="mobile-conversation-time">{relativeTime(conversation.updated_at || conversation.created_at)}</span>
                </button>
                <button className="mobile-conversation-more" onClick={() => setMenuTarget({ type: 'conversation', id: conversation.id })} aria-label={text('chatActionsFor',{name:titleForConversation(conversation)})} title={text('chatActions')}><Icon name="more" /></button>
              </div>
            ))}
            {recent.filter(matchesQuery).length === 0 && <div className="mobile-nav-empty">{text(query ? 'noMatches' : 'noRecent')}</div>}
          </section>}

          {props.chatConfig?.archive === true && archivedConversations.length > 0 && <section className="mobile-nav-section mobile-archived-section" aria-label={text('archivedChats')}>
            <button className="mobile-archived-toggle" onClick={() => setArchivedOpen(value => !value)} aria-expanded={archivedOpen}>
              <span>{text('archivedCount',{n:numberFormatter.format(archivedConversations.length)})}</span><Icon name="chevron" className={archivedOpen ? 'is-open' : ''} />
            </button>
            {archivedOpen && archivedConversations.map(conversation => (
              <div className="mobile-conversation-row" key={conversation.id}>
                <button className="mobile-conversation-open" onClick={() => openConversation(conversation.id)} title={titleForConversation(conversation)}>
                  <span className="mobile-conversation-name">{titleForConversation(conversation)}</span>
                  <span className="mobile-conversation-time">{relativeTime(conversation.updated_at || conversation.created_at)}</span>
                </button>
                <button className="mobile-conversation-more" onClick={() => setMenuTarget({ type: 'conversation', id: conversation.id })} aria-label={text('chatActionsFor',{name:titleForConversation(conversation)})} title={text('chatActions')}><Icon name="more" /></button>
              </div>
            ))}
          </section>}
        </nav>
        <div className="mobile-drawer-bottom">
          <div className="mobile-release-entry" style={{fontSize:12}}><FrontReleaseNotes/></div>
          <div className="mobile-drawer-public-slots">
            {drawerOpen ? publicHeaderSlots || <button className="mobile-nav-entry mobile-public-entry-unavailable" disabled title={text('unavailableEntry')}><Icon name="workbench" /><span>{text('noPublicEntry')}</span></button> : null}
          </div>
          {!supportedNavigationEntries.some(entry => navigationRoute(entry)?.view === 'set') && <button className="mobile-nav-entry mobile-settings-entry" onClick={() => navigate('set')}><Icon name="settings" /><span>{text('settings')}</span></button>}
        </div>
      </aside>

      {menuTarget?.type === 'project' && selectedProject && <div className="mobile-sheet-backdrop" onClick={() => setMenuTarget(null)}>
        <div className="mobile-sheet" onClick={event => event.stopPropagation()} role="menu" aria-label={text('projectActions')}>
          <div className="mobile-sheet-title">{selectedProject.name}</div>
          <button onClick={() => { const id = selectedProject.id; setMenuTarget(null); beginProjectChat(id) }}><Icon name="plus" />{text('newProjectChat')}</button>
          <button onClick={() => { const id = selectedProject.id; setMenuTarget(null); onRenameProject(id) }}><Icon name="edit" />{text('renameProject')}</button>
          <button className="mobile-sheet-danger" onClick={() => { void deleteProject(selectedProject.id) }}><Icon name="trash" />{text('deleteProject')}</button>
          <button className="sheet-cancel" onClick={() => setMenuTarget(null)}>{text('cancel')}</button>
        </div>
      </div>}

      {menuTarget?.type === 'conversation' && selectedConversation && <div className="mobile-sheet-backdrop" onClick={() => setMenuTarget(null)}>
        <div className="mobile-sheet" onClick={event => event.stopPropagation()} role="menu" aria-label={text('chatActions')}>
          <div className="mobile-sheet-title">{titleForConversation(selectedConversation)}</div>
          <button disabled={selectedConversation.turn_busy} title={selectedConversation.turn_busy ? text('busy') : undefined} onClick={() => { const id = selectedConversation.id; setMenuTarget(null); onRename(id) }}><Icon name="edit" />{text('renameChat')}</button>
          {onPin && <button disabled={selectedConversation.turn_busy} title={selectedConversation.turn_busy ? text('busy') : undefined} onClick={() => { void Promise.resolve(onPin(selectedConversation.id, !selectedConversation.pinned)).then(() => setMenuTarget(null)).catch(reason => setActionError(displayFailure(reason,'pinFailed'))) }}><Icon name="pin" />{text(selectedConversation.pinned ? 'unpin' : 'pin')}</button>}
          {onShare && <button disabled={selectedConversation.turn_busy} title={selectedConversation.turn_busy ? text('busy') : undefined} onClick={() => { const id = selectedConversation.id; onShare(id); setMenuTarget(null) }}><Icon name="share" />{text('share')}</button>}
          {onUnread && <button disabled={selectedConversation.turn_busy} title={selectedConversation.turn_busy ? text('busy') : undefined} onClick={() => { void Promise.resolve(onUnread(selectedConversation.id)).then(() => setMenuTarget(null)).catch(reason => setActionError(displayFailure(reason,'unreadFailed'))) }}><Icon name="unread" />{text('markUnread')}</button>}
          <button disabled={selectedConversation.turn_busy} title={selectedConversation.turn_busy ? text('busy') : undefined} onClick={() => { void forkConversation(selectedConversation.id) }}><Icon name="branch" />{text('fork')}</button>
          <button disabled={Boolean(selectedConversation.professional_profile || selectedConversation.turn_busy)} title={selectedConversation.turn_busy ? text('busy') : selectedConversation.professional_profile ? text('projectFixed') : undefined} onClick={() => setMenuTarget({ type: 'move', id: selectedConversation.id })}><Icon name="folder" />{text('move')}</button>
          <button disabled={selectedConversation.turn_busy} title={selectedConversation.turn_busy ? text('busy') : undefined} onClick={() => void archiveConversation(selectedConversation.id, !selectedConversation.archived)}><Icon name="archive" />{text(selectedConversation.archived ? 'unarchive' : 'archive')}</button>
          <button className="mobile-sheet-danger" disabled={selectedConversation.turn_busy} title={selectedConversation.turn_busy ? text('busy') : undefined} onClick={() => void deleteConversation(selectedConversation.id)}><Icon name="trash" />{text('deleteChat')}</button>
          {selectedConversation.professional_profile && <div className="mobile-sheet-hint">{text('projectFixed')}</div>}
          <button className="sheet-cancel" onClick={() => setMenuTarget(null)}>{text('cancel')}</button>
        </div>
      </div>}

      {menuTarget?.type === 'move' && selectedConversation && <div className="mobile-sheet-backdrop" onClick={() => setMenuTarget(null)}>
        <div className="mobile-sheet" onClick={event => event.stopPropagation()} role="menu" aria-label={text('moveMenu')}>
          <div className="mobile-sheet-title">{text('move')}</div>
          {projects.filter(project => project.id !== selectedConversation.project).map(project => <button key={project.id} disabled={selectedConversation.turn_busy} title={selectedConversation.turn_busy ? text('busy') : undefined} onClick={() => { void moveConversation(selectedConversation.id, project.id) }}><Icon name="folder" />{project.name}</button>)}
          {projects.filter(project => project.id !== selectedConversation.project).length === 0 && <div className="mobile-sheet-hint">{text('noOtherProjects')}</div>}
          <button className="sheet-cancel" onClick={() => setMenuTarget({ type: 'conversation', id: selectedConversation.id })}>{text('back')}</button>
        </div>
      </div>}

      {!prompt && (actionMessage || operationError) && <div className="mobile-action-error" role="alert"><span>{actionMessage || operationError}</span><button onClick={() => setActionError(null)} aria-label={text('dismiss')}><Icon name="close" /></button></div>}
      {!prompt && operationFeedback}
      {prompt && <PromptSheet prompt={prompt} setPrompt={setPrompt} />}
      {shareDialogConvId && <ConversationShareDialog key={`${account?.tenant_id || ''}:${account?.id || ''}:${shareDialogConvId}`} conversationId={shareDialogConvId} onClose={onCloseShareDialog} />}
    </div>
  )
}
