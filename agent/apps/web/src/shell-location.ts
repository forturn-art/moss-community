// Tab-local navigation only. Never store credentials, drafts or execution state.
export interface ShellLocation {
  version: 1
  mode: 'entry' | 'front' | 'admin'
  fview: 'chat' | 'board' | 'cap' | 'res' | 'lib' | 'kb' | 'set' | 'conversation-list' | 'plugin'
  aview: 'authorization' | 'ops' | 'tenant' | 'host' | 'acap' | 'ares' | 'tooladmin' | 'pub' | 'devledger' | 'cfg' | 'memory' | 'fde-testing' | 'pluginadmin'
  currentConvId: string | null
  pendingProjectId: string | null
  pendingResourceId: string | null
  pendingCapabilityId: string | null
  pendingToolAdmin: string | null
  pendingFrontTool?: string | null
  pendingToolResourceId?: string | null
  pluginPage?: string | null
  pendingTaskId: string | null
  pendingFrontPlugin?: string | null
  frontEntryId?: string | null
  adminEntryId?: string | null
}
interface Owner {id?: string; account_id?: string; tenant_id?: string; permissions?: string[]}
const fronts = new Set(['chat', 'board', 'cap', 'res', 'lib', 'kb', 'set', 'conversation-list', 'plugin'])
const admins = new Set(['authorization', 'ops', 'tenant', 'host', 'acap', 'ares', 'tooladmin', 'pub', 'devledger', 'cfg', 'memory', 'fde-testing', 'pluginadmin'])
const previousAdminPages = new Map<string, {view:'tenant'|'authorization'; section:string}>([
  ['user', {view:'tenant', section:'users'}],
  ['permission-catalog', {view:'authorization', section:'catalog'}],
  ['business-authorization', {view:'authorization', section:'business'}],
  ['platforms', {view:'authorization', section:'sites'}],
])
const migrated = new Set(['devledger','diagnostics','development-assets','fde-task-management','fde-testing','backend-dev-bot'])
function withoutMigratedTools(value: ShellLocation): ShellLocation {
  const retired = (...ids: (string | null | undefined)[]) => ids.some(id => !!id && migrated.has(id))
  const admin = retired(value.aview, value.adminEntryId, value.pendingToolAdmin)
  const front = retired(value.frontEntryId, value.pendingFrontPlugin, value.pendingFrontTool)
  return {
    ...value,
    ...(admin ? {aview:'tenant', adminEntryId:null, pendingToolAdmin:null} as const : {}),
    ...(front ? {fview:value.fview === 'board' ? 'board' : 'chat', frontEntryId:null,
      pendingFrontPlugin:null, pendingFrontTool:null, pendingToolResourceId:null, pendingTaskId:null} as const : {}),
    ...((admin && value.mode === 'admin') || (front && value.mode === 'front') ? {pluginPage:null} : {}),
  }
}
function key(owner: Owner | null): string | null {
  const id = owner?.account_id || owner?.id
  return id && owner?.tenant_id ? `dsh_shell_location:${JSON.stringify([owner.tenant_id, id])}` : null
}
function identifier(value: unknown): string | null {
  return typeof value === 'string' && value.length > 0 && value.length <= 256 ? value : null
}
function taskIdentifier(value: unknown): string | null {
  return typeof value === 'string' && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(value) ? value : null
}
export function readShellLocation(owner: Owner, storage?: Pick<Storage, 'getItem'>, adminEntries?: ReadonlySet<string>): ShellLocation | null {
  try {
    const ownerKey = key(owner)
    if (!ownerKey) return null
    if (!storage && typeof window !== 'undefined') {
      const linked = readShellUrl(window.location.search, adminEntries)
      const historyOwner = window.history.state?.dshOwner
      if (linked && (!Array.isArray(historyOwner) || JSON.stringify(historyOwner) === JSON.stringify([owner.tenant_id, owner.account_id || owner.id]))) {
        const canAdmin = owner.permissions?.some(p => ['tenant:admin', 'platform:admin', 'tenant:manage', 'account:manage', 'account:manage_tenant', 'group:manage', 'group:manage_tenant', 'org:manage', 'audit:read'].includes(p))
        return linked.mode === 'admin' && !canAdmin ? {...linked, mode:'front', fview:'chat', aview:'tenant', adminEntryId:null, pendingToolAdmin:null, pendingResourceId:null, pendingCapabilityId:null, pluginPage:null} : linked
      }
      // A retired front bookmark must not resume the tab's previous admin page.
      const query = new URLSearchParams(window.location.search)
      if (query.get('dsh_view') === 'platforms' && (query.get('dsh_mode') ?? 'front') === 'front') return linked
      if (!linked && query.getAll('dsh_mode').includes('admin')) return readShellUrl('?dsh_mode=front&dsh_view=chat')
    }
    const value = JSON.parse((storage ?? window.sessionStorage).getItem(ownerKey) || 'null')
    if (value?.aview === 'sessions') return null
    if (!value || value.version !== 1 || !['entry', 'front', 'admin'].includes(value.mode) || !fronts.has(value.fview) || (!admins.has(value.aview) && !routeIdentifier(value.aview))) return null
    const moved = previousAdminPages.get(value.aview)
    const adminView = moved?.view ?? value.aview
    const legacyAdminEntry = !admins.has(adminView) && adminEntries?.has(adminView) ? routeIdentifier(adminView) : null
    if (!admins.has(adminView) && !legacyAdminEntry) return null
    const canAdmin = owner.permissions?.some(p => ['tenant:admin', 'platform:admin', 'tenant:manage', 'account:manage', 'account:manage_tenant', 'group:manage', 'group:manage_tenant', 'org:manage', 'audit:read'].includes(p))
    return withoutMigratedTools({
      version: 1, mode: value.mode === 'admin' && !canAdmin ? 'front' : value.mode,
      fview: value.fview, aview: canAdmin ? (value.aview === 'devledger' || legacyAdminEntry ? 'pluginadmin' : adminView) : 'tenant',
      currentConvId: identifier(value.currentConvId), pendingProjectId: identifier(value.pendingProjectId),
      pendingResourceId: canAdmin ? identifier(value.pendingResourceId) : null,
      pendingCapabilityId: canAdmin ? identifier(value.pendingCapabilityId) : null,
      pendingToolAdmin: canAdmin ? (value.aview === 'devledger' ? 'diagnostics' : legacyAdminEntry ? null : identifier(value.pendingToolAdmin)) : null,
      pendingFrontTool: routeIdentifier(value.pendingFrontTool), pendingToolResourceId: identifier(value.pendingToolResourceId), pluginPage: value.mode === 'admin' ? (canAdmin ? moved?.section ?? routeIdentifier(value.pluginPage) : null) : routeIdentifier(value.pluginPage),
      pendingTaskId: taskIdentifier(value.pendingTaskId),
      pendingFrontPlugin: identifier(value.pendingFrontPlugin),
      frontEntryId: identifier(value.frontEntryId),
      adminEntryId: canAdmin ? (value.aview === 'devledger' ? null : moved?.view || legacyAdminEntry || identifier(value.adminEntryId)) : null,
    })
  } catch { return null }
}
export function saveShellLocation(owner: Owner | null, value: ShellLocation, storage?: Pick<Storage, 'setItem'>): void {
  try { const ownerKey = key(owner); if (ownerKey) (storage ?? window.sessionStorage).setItem(ownerKey, JSON.stringify(value)) } catch { /* Storage unavailable: navigation still works. */ }
}
export function clearShellLocation(owner: Owner | null, storage?: Pick<Storage, 'removeItem'>): void {
  try { const ownerKey = key(owner); if (ownerKey) (storage ?? window.sessionStorage).removeItem(ownerKey) } catch { /* best effort */ }
}

export function clearLegacyShellPreferences(storage?: Pick<Storage, 'removeItem'>): void {
  try {
    const target = storage ?? window.localStorage
    for (const name of ['dsh_sidebar_width', 'dsh_sidebar_collapsed', 'dsh_admin_collapsed', 'dsh_front_nav_collapsed', 'dsh_admin_nav_collapsed', 'dsh_expanded_projects']) target.removeItem(name)
  } catch { /* Storage unavailable: navigation remains account-scoped. */ }
}

// Only explicit navigation identifiers enter a public URL; never serialize opaque
// plugin context, filters, drafts or identity. Business APIs still authorize IDs.
const URL_KEYS = ['dsh_mode','dsh_view','dsh_entry','dsh_plugin','dsh_tool','dsh_tab','conversation_id','project_id','resource_id','capability_id','tool_resource_id','task_id']
function routeIdentifier(value: unknown): string | null {
  return typeof value === 'string' && /^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}$/.test(value) ? value : null
}
export function readShellUrl(search: string, adminEntries?: ReadonlySet<string>): ShellLocation | null {
  const q = new URLSearchParams(search)
  if (URL_KEYS.some(name => q.getAll(name).length > 1)) return null
  const mode = q.get('dsh_mode') || (q.has('dsh_view') ? 'front' : '')
  if (mode === 'front' && q.get('dsh_view') === 'platforms') {
    for (const key of URL_KEYS) q.delete(key)
    q.set('dsh_view', 'chat')
  }
  const requested = q.get('dsh_view')
  if (mode === 'admin' && requested === 'sessions') return null
  const moved = mode === 'admin' && requested ? previousAdminPages.get(requested) : undefined
  const view = moved?.view ?? requested
  // A retired shell view can identify a current catalog entry. The shell
  // never infers a plugin or grants access from this historical identifier.
  const legacyAdminEntry = mode === 'admin' && view && !admins.has(view) && adminEntries?.has(view) ? routeIdentifier(view) : null
  if (!['entry','front','admin'].includes(mode) || (mode !== 'entry' && !(mode === 'front' ? fronts : admins).has(view || '') && !legacyAdminEntry)) return null
  const plugin = routeIdentifier(q.get('dsh_plugin'))
  if ((view === 'plugin' || view === 'pluginadmin') && !plugin) return null
  return withoutMigratedTools({version:1, mode:mode as ShellLocation['mode'], fview: mode === 'front' ? view as ShellLocation['fview'] : 'chat', aview: mode === 'admin' ? legacyAdminEntry ? 'pluginadmin' : view as ShellLocation['aview'] : 'tenant',
    currentConvId: view === 'chat' ? identifier(q.get('conversation_id')) : null,
    pendingProjectId: view === 'chat' ? identifier(q.get('project_id')) : null,
    pendingResourceId: view === 'ares' ? identifier(q.get('resource_id')) : null,
    pendingCapabilityId: view === 'acap' ? identifier(q.get('capability_id')) : null,
    pendingToolAdmin: mode === 'admin' && !legacyAdminEntry ? plugin : null,
    pendingFrontPlugin: mode === 'front' ? plugin : null,
    frontEntryId: mode === 'front' ? routeIdentifier(q.get('dsh_entry')) : null,
    adminEntryId: mode === 'admin' ? moved?.view || legacyAdminEntry || routeIdentifier(q.get('dsh_entry')) : null,
    pendingFrontTool: (view === 'board' || view === 'plugin') ? routeIdentifier(q.get('dsh_tool')) : null,
    pendingToolResourceId: (view === 'board' || view === 'plugin') ? identifier(q.get('tool_resource_id')) : null,
    pluginPage: moved?.section ?? routeIdentifier(q.get('dsh_tab')),
    pendingTaskId: (view === 'board' || view === 'plugin') ? taskIdentifier(q.get('task_id')) : null})
}
export function shellLocationHref(value: ShellLocation, current: string): string {
  const url = new URL(current, 'https://navigation.invalid')
  for (const key of URL_KEYS) url.searchParams.delete(key)
  const q = url.searchParams, admin = value.mode === 'admin', view = admin ? value.aview : value.fview
  q.set('dsh_mode', value.mode)
  const put = (key: string, value: unknown, route = false) => { const safe = route ? routeIdentifier(value) : identifier(value); if (safe) q.set(key, safe) }
  if (value.mode !== 'entry') {
    q.set('dsh_view', view)
    put('dsh_entry', admin ? value.adminEntryId : value.frontEntryId, true)
    if (view === 'plugin' || view === 'pluginadmin' || view === 'tooladmin') put('dsh_plugin', admin ? value.pendingToolAdmin : value.pendingFrontPlugin, true)
    if (!admin && view === 'chat') { put('conversation_id',value.currentConvId); if (!value.currentConvId) put('project_id',value.pendingProjectId) }
    if (!admin && (view === 'board' || view === 'plugin')) { put('dsh_tool',value.pendingFrontTool,true); put('tool_resource_id',value.pendingToolResourceId); put('task_id',taskIdentifier(value.pendingTaskId)) }
    if (admin && view === 'ares') put('resource_id',value.pendingResourceId)
    if (admin && view === 'acap') put('capability_id',value.pendingCapabilityId)
    if (view === 'plugin' || view === 'pluginadmin' || view === 'tenant' || view === 'authorization' || (view === 'board' && value.pendingFrontTool)) put('dsh_tab',value.pluginPage,true)
  }
  return url.pathname + '?' + q.toString() + url.hash
}
export function syncShellUrl(owner: Owner, value: ShellLocation, method: 'push' | 'replace'): void {
  const href = shellLocationHref(value, window.location.pathname + window.location.search + window.location.hash)
  const current = window.location.pathname + window.location.search + window.location.hash
  const state = {...window.history.state, dshOwner:[owner.tenant_id, owner.account_id || owner.id]}
  if (href !== current) {
    if (method === 'push') delete state.dshIamDetail
    window.history[method === 'push' ? 'pushState' : 'replaceState'](state, '', href)
  } else if (JSON.stringify(window.history.state?.dshOwner) !== JSON.stringify(state.dshOwner)) window.history.replaceState(state, '', href)
}
