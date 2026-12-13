export type MobileConversation = {
  id: string
  name: string
  archived?: boolean
  project?: string | null
  updated_at?: string | null
  created_at?: string | null
}

export type MobileProjectRef = { id: string }
export type MobileRoute = 'chat' | 'set'

export function resolveMobileRoute(view: string): MobileRoute {
  return view === 'set' ? view : 'chat'
}

export function mobileQueryOverride(search: string): boolean | null {
  const value = new URLSearchParams(search).get('mobile')
  return value === '0' ? false : value === '1' ? true : null
}

export function mobileCollapsedProjectsStorageKey(account: { tenant_id?: string | null; id?: string | null; username?: string | null } | null) {
  return `dsh_mobile_collapsed_projects:${account?.tenant_id || 'tenant'}:${account?.id || account?.username || 'current'}`
}

export const MOBILE_PROJECT_CONVERSATIONS_PER_PAGE = 3

function byRecentActivity(a: MobileConversation, b: MobileConversation) {
  const aTime = String(a.updated_at || a.created_at || '')
  const bTime = String(b.updated_at || b.created_at || '')
  return bTime.localeCompare(aTime)
}

export function groupMobileConversations<T extends MobileConversation>(conversations: T[], projects: MobileProjectRef[]) {
  const active = conversations.filter(conversation => !conversation.archived).sort(byRecentActivity)
  const projectIds = new Set(projects.map(project => project.id))
  const byProject = new Map<string, T[]>(
    projects.map(project => [project.id, active.filter(conversation => conversation.project === project.id)]),
  )
  // Keep conversations visible when the project catalog is still loading or a
  // referenced project is unavailable; a failed project read must not hide chats.
  const recent = active.filter(conversation => !conversation.project || !projectIds.has(conversation.project))
  return { byProject, recent }
}

export function mobileProjectConversationPage<T>(items: T[], visibleCount = MOBILE_PROJECT_CONVERSATIONS_PER_PAGE): T[] {
  return items.slice(0, Math.max(0, visibleCount))
}

export function nextMobileProjectVisibleCount(currentCount: number, totalCount: number) {
  return Math.min(totalCount, Math.max(0, currentCount) + MOBILE_PROJECT_CONVERSATIONS_PER_PAGE)
}
