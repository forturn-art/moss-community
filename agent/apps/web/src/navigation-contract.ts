import type { ConversationCategory } from './conversation-api'
import type {MessageDescriptor} from '../../../packages/dsh-ui/messages.mjs'

export type NavigationLabelResolver = (descriptor: unknown, fallback: string) => string
const originalLabel: NavigationLabelResolver = (_descriptor, fallback) => fallback
interface LabelPresentation {
  label_source?: 'default' | 'user'
  label_descriptor?: MessageDescriptor
}

export type NavigationSide = 'front' | 'admin'
export type NavigationPlacement = 'sidebar' | 'bottom'

/** Public same-window and cross-tab hints that authenticated navigation may have changed. */
export const NAVIGATION_CHANGE_EVENT = 'dsh:navigation-changed'
export const PLUGIN_DISPLAY_CHANGE_EVENT = 'dsh:plugin-display-changed'
export const NAVIGATION_REFRESH_STORAGE_KEY = 'dsh:navigation-refresh'

export interface NavigationBindingBuiltin {
  kind: 'builtin'
  target: string
}

export interface NavigationBindingHostedPlugin {
  kind: 'hosted-plugin'
  plugin_id: string
  view: NavigationSide
}

export type NavigationBinding = NavigationBindingBuiltin | NavigationBindingHostedPlugin

export interface WorkspaceModeDeclaration { label: string; owns_sidebar: boolean }

function workspaceModeDeclaration(value: unknown): WorkspaceModeDeclaration | undefined {
  if (!isRecord(value) || typeof value.label !== 'string' || !value.label.trim() || value.label.trim().length > 40 || typeof value.owns_sidebar !== 'boolean') return undefined
  return {label:value.label.trim(),owns_sidebar:value.owns_sidebar}
}

export interface NavigationCatalogEntry extends LabelPresentation {
  id: string
  side: NavigationSide
  label: string
  icon: string
  default_icon?: string
  shell_icon?: string
  source?: string
  provider_id?: string
  ready?: boolean
  enabled?: boolean
  required_permissions?: string[]
  required_any_permissions?: string[]
  binding: NavigationBinding
  protected?: boolean
  workspace_mode?: WorkspaceModeDeclaration
}

export interface NavigationMenuOverride extends LabelPresentation {
  id: string
  side: NavigationSide
  label?: string
  icon?: string
  iconMode?: 'original' | 'palette'
  group?: string
  visible?: boolean
  placement?: NavigationPlacement
}

export interface NavigationGroup extends LabelPresentation {
  id: string
  label: string
  side: NavigationSide
}

export interface NavigationConfig {
  menus: NavigationMenuOverride[]
  groups: NavigationGroup[]
  frontDefault?: string
  adminDefault?: string
  showSwitch?: boolean
  rememberDays?: number
  chat?: Record<string, unknown>
  nav?: Partial<Record<NavigationSide, Record<string, unknown>>>
  bottom?: Partial<Record<NavigationSide, Record<string, unknown>>>
  list?: Record<string, unknown>
  footerLayout?: 'compact' | 'twoRows'
}

export interface NavigationSnapshot {
  config: NavigationConfig
  catalog: NavigationCatalogEntry[]
  revision: number
  catalog_revision: string
  fallback?: boolean
}

export interface VisibleNavigationEntry extends NavigationCatalogEntry {
  label: string
  icon: string
  iconMode?: 'original' | 'palette'
  group: string
  placement: NavigationPlacement
}

export type NavigationRoute =
  | { side: 'front'; view: 'chat' | 'board' | 'cap' | 'res' | 'lib' | 'kb' | 'set' | 'conversation-list' | 'plugin'; pluginId?: string }
  | { side: 'admin'; view: 'authorization' | 'ops' | 'tenant' | 'host' | 'acap' | 'ares' | 'tooladmin' | 'pub' | 'devledger' | 'cfg' | 'memory' | 'fde-testing' | 'pluginadmin'; pluginId?: string }

const RETIRED_FDE_ENTRIES = new Set(['fde-task-management', 'fde-testing', 'diagnostics', 'development-assets', 'backend-dev-bot'])
function isRetiredFdeEntry(entry: NavigationCatalogEntry): boolean {
  const target = entry.binding.kind === 'hosted-plugin' ? entry.binding.plugin_id : entry.binding.target
  return [entry.id, entry.provider_id, target].some(id => typeof id === 'string' && RETIRED_FDE_ENTRIES.has(id))
}

const SIDES = new Set<NavigationSide>(['front', 'admin'])
const PLACEMENTS = new Set<NavigationPlacement>(['sidebar', 'bottom'])
const IDENTIFIER = /^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}$/
const PLUGIN_ID = /^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$/
const FRONT_TARGETS = new Set(['chat', 'board', 'cap', 'res', 'lib', 'kb', 'set', 'conversation-list'])
const ADMIN_TARGETS = new Set(['authorization', 'ops', 'tenant', 'host', 'acap', 'ares', 'tooladmin', 'pub', 'devledger', 'cfg', 'memory', 'fde-testing'])

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value)
}

// Optional display metadata is fully validated by the public resolver before use.
function labelPresentation(value: Record<string, unknown>): LabelPresentation {
  return {
    ...(value.label_source === 'default' || value.label_source === 'user' ? {label_source: value.label_source} : {}),
    ...(isRecord(value.label_descriptor) ? {label_descriptor: value.label_descriptor as unknown as MessageDescriptor} : {}),
  }
}

function isBinding(value: unknown): value is NavigationBinding {
  if (!isRecord(value)) return false
  if (value.kind === 'builtin') return typeof value.target === 'string' && value.target.length > 0
  return value.kind === 'hosted-plugin' && typeof value.plugin_id === 'string' && PLUGIN_ID.test(value.plugin_id) && SIDES.has(value.view as NavigationSide)
}

/** Resolve only catalog-declared bindings into routes implemented by this shell. */
export function navigationRoute(entry: VisibleNavigationEntry): NavigationRoute | null {
  if (!entry.enabled || !entry.ready || isRetiredFdeEntry(entry)) return null
  if (entry.binding.kind === 'hosted-plugin') {
    if (entry.binding.view !== entry.side || !PLUGIN_ID.test(entry.binding.plugin_id)) return null
    return entry.side === 'front'
      ? { side: 'front', view: 'plugin', pluginId: entry.binding.plugin_id }
      : { side: 'admin', view: 'pluginadmin', pluginId: entry.binding.plugin_id }
  }
  if (entry.side === 'front' && FRONT_TARGETS.has(entry.binding.target)) {
    return { side: 'front', view: entry.binding.target as Extract<NavigationRoute, { side: 'front' }>['view'] }
  }
  if (entry.side === 'admin' && ADMIN_TARGETS.has(entry.binding.target)) {
    return { side: 'admin', view: entry.binding.target as Extract<NavigationRoute, { side: 'admin' }>['view'] }
  }
  return null
}

function parseCatalogEntry(value: unknown): NavigationCatalogEntry | null {
  if (!isRecord(value) || typeof value.id !== 'string' || !IDENTIFIER.test(value.id) || !SIDES.has(value.side as NavigationSide) || typeof value.label !== 'string' || typeof value.icon !== 'string' || !isBinding(value.binding)) return null
  if (!['builtin', 'plugin'].includes(String(value.source)) || typeof value.provider_id !== 'string' || typeof value.enabled !== 'boolean' || typeof value.ready !== 'boolean') return null
  if (value.binding.kind === 'hosted-plugin' && value.binding.view !== value.side) return null
  if (!Array.isArray(value.required_permissions) || value.required_permissions.some(item => typeof item !== 'string')) return null
  const permissions = value.required_permissions as string[]
  const alternatives = value.required_any_permissions
  if (alternatives !== undefined && (!Array.isArray(alternatives) || !alternatives.every(key => typeof key === 'string'))) return null
  return {
    id: value.id,
    side: value.side as NavigationSide,
    label: value.label,
    ...labelPresentation(value),
    icon: value.icon,
    ...(typeof value.default_icon === 'string' ? { default_icon: value.default_icon } : {}),
    ...(typeof value.shell_icon === 'string' ? { shell_icon: value.shell_icon } : {}),
    source: value.source as string,
    provider_id: value.provider_id,
    ready: value.ready,
    enabled: value.enabled,
    required_permissions: permissions,
    ...(Array.isArray(alternatives) ? {required_any_permissions:alternatives} : {}),
    binding: value.binding,
    ...(value.protected === true ? { protected: true } : {}),
    ...(value.side === 'front' && value.binding.kind === 'hosted-plugin' && workspaceModeDeclaration(value.workspace_mode) ? { workspace_mode:workspaceModeDeclaration(value.workspace_mode) } : {}),
  }
}

function parseConfig(value: unknown): NavigationConfig | null {
  if (!isRecord(value) || !Array.isArray(value.menus) || !Array.isArray(value.groups)) return null
  const menus = value.menus.flatMap((item): NavigationMenuOverride[] => {
    if (!isRecord(item) || typeof item.id !== 'string' || !IDENTIFIER.test(item.id) || !SIDES.has(item.side as NavigationSide)) return []
    return [{
      id: item.id,
      side: item.side as NavigationSide,
      ...(typeof item.label === 'string' ? { label: item.label } : {}),
      ...labelPresentation(item),
      ...(typeof item.icon === 'string' ? { icon: item.icon } : {}),
      ...(item.iconMode === 'original' || item.iconMode === 'palette' ? { iconMode: item.iconMode } : {}),
      ...(typeof item.group === 'string' ? { group: item.group } : {}),
      ...(typeof item.visible === 'boolean' ? { visible: item.visible } : {}),
      ...(PLACEMENTS.has(item.placement as NavigationPlacement) ? { placement: item.placement as NavigationPlacement } : {}),
    }]
  })
  const groups = value.groups.flatMap((item): NavigationGroup[] => {
    if (!isRecord(item) || typeof item.id !== 'string' || !IDENTIFIER.test(item.id) || typeof item.label !== 'string' || !SIDES.has(item.side as NavigationSide)) return []
    return [{ id: item.id, label: item.label, side: item.side as NavigationSide, ...labelPresentation(item) }]
  })
  const sideConfig = (side: NavigationSide) => isRecord(value.nav) && isRecord(value.nav[side]) ? value.nav[side] as Record<string, unknown> : undefined
  const bottomConfig = (side: NavigationSide) => isRecord(value.bottom) && isRecord(value.bottom[side]) ? value.bottom[side] as Record<string, unknown> : undefined
  return {
    menus,
    groups,
    ...(typeof value.frontDefault === 'string' ? { frontDefault: value.frontDefault } : {}),
    ...(typeof value.adminDefault === 'string' ? { adminDefault: value.adminDefault } : {}),
    ...(typeof value.showSwitch === 'boolean' ? { showSwitch: value.showSwitch } : {}),
    ...(typeof value.rememberDays === 'number' && Number.isFinite(value.rememberDays) ? { rememberDays: value.rememberDays } : {}),
    ...(isRecord(value.chat) ? { chat: value.chat } : {}),
    ...(sideConfig('front') || sideConfig('admin') ? { nav: { ...(sideConfig('front') ? { front: sideConfig('front') } : {}), ...(sideConfig('admin') ? { admin: sideConfig('admin') } : {}) } } : {}),
    ...(bottomConfig('front') || bottomConfig('admin') ? { bottom: { ...(bottomConfig('front') ? { front: bottomConfig('front') } : {}), ...(bottomConfig('admin') ? { admin: bottomConfig('admin') } : {}) } } : {}),
    ...(isRecord(value.list) ? { list: value.list } : {}),
    ...(value.footerLayout === 'compact' || value.footerLayout === 'twoRows' ? { footerLayout: value.footerLayout } : {}),
  }
}

export function parseNavigationSnapshot(payload: unknown): NavigationSnapshot | null {
  if (!isRecord(payload) || payload.ok !== true || !isRecord(payload.result)) return null
  const result = payload.result
  const config = parseConfig(result.config)
  if (!config || !Array.isArray(result.catalog) || !Number.isInteger(result.revision) || typeof result.catalog_revision !== 'string') return null
  const catalog = result.catalog.map(parseCatalogEntry)
  if (catalog.some(entry => !entry)) return null
  return {
    config,
    catalog: catalog as NavigationCatalogEntry[],
    revision: result.revision as number,
    catalog_revision: result.catalog_revision,
    ...(result.fallback === true ? { fallback: true } : {}),
  }
}

function authorized(entry: NavigationCatalogEntry, permissions: readonly string[]): boolean {
  if (entry.ready === false || entry.enabled === false || isRetiredFdeEntry(entry)) return false
  const required = entry.required_permissions || []
  const any = entry.required_any_permissions || []
  return permissions.includes('platform:admin') || (required.every(key => permissions.includes(key)) && (!any.length || any.some(key => permissions.includes(key))))
}

// Recognize framework defaults by their stable route or group, including older saved names.
const frameworkAdminEntries: Readonly<Record<string, readonly string[]>> = {
  tenant: ['租户管理', '租户与用户', '用户与权限'],
  authorization: ['授权管理', '权限管理'],
  ops: ['运营数据'],
  cfg: ['系统配置'],
  host: ['能力/插件治理', '插件治理', '能力与插件治理'],
  pub: ['版本发布'],
  sessions: ['智能会话'],
  memory: ['记忆', '我的记忆'],
}
const frameworkAdminGroups: Readonly<Record<string, readonly string[]>> = {
  'admin:tenant': ['租户管理', '租户与授权'],
  'admin:plugins': ['插件管理', '插件治理'],
  'admin:sessions': ['智能会话'],
  'admin:fde': ['FDE开发管理'],
  system: ['系统配置'],
}

function frameworkAdminLabel(
  names: Readonly<Record<string, readonly string[]>>, kind: 'entry' | 'group',
  id: string, label: string, resolve: NavigationLabelResolver,
): string | undefined {
  if (!Object.prototype.hasOwnProperty.call(names, id) || !names[id].includes(label)) return undefined
  return resolve({namespace: 'platform.shell', key: `nav.adminMenu.${kind}.${id.replace(':', '.')}`, params: {}, fallback: label}, label)
}

export function navigationEntries(snapshot: NavigationSnapshot, side: NavigationSide, permissions: readonly string[], includeHidden = false, resolve: NavigationLabelResolver = originalLabel): VisibleNavigationEntry[] {
  const groups = new Map(snapshot.config.groups.filter((group) => group.side === side).map((group) => [group.id, group]))
  const catalog = new Map(snapshot.catalog.filter((entry) => entry.side === side && authorized(entry, permissions)).map((entry) => [entry.id, entry]))
  const seen = new Set<string>()
  const result: VisibleNavigationEntry[] = []
  for (const menu of snapshot.config.menus) {
    if (menu.side !== side || seen.has(menu.id)) continue
    const entry = catalog.get(menu.id)
    if (!entry || (menu.visible === false && !includeHidden && entry.id !== 'menu-settings')) continue
    const group = menu.group && groups.has(menu.group) ? menu.group : (entry.protected ? 'system' : '')
    if (!group && entry.id !== 'menu-settings') continue
    seen.add(menu.id)
    const label = menu.label?.trim() || entry.label
    const framework = side === 'admin' && entry.binding.kind === 'builtin' && entry.binding.target === entry.id
      ? frameworkAdminLabel(frameworkAdminEntries, 'entry', entry.id, label, resolve)
      : undefined
    result.push({
      ...entry,
      label: framework ?? (menu.label_source === 'default' || !menu.label?.trim()
        ? resolve(menu.label_descriptor || entry.label_descriptor, label)
        : label),
      icon: menu.icon || entry.icon,
      iconMode: menu.iconMode,
      group,
      placement: menu.placement || 'sidebar',
    })
  }
  // The menu editor is the recovery path for a bad layout and cannot be hidden or moved off the sidebar.
  const settings = catalog.get('menu-settings')
  if (settings && !seen.has(settings.id)) {
    result.push({ ...settings, label: resolve(settings.label_descriptor, settings.label), group: 'system', placement: 'sidebar' })
  } else if (settings) {
    const current = result.find((entry) => entry.id === settings.id)
    if (current) { current.group = 'system'; current.placement = 'sidebar' }
  }
  return result
}

export function navigationGroups(snapshot: NavigationSnapshot, side: NavigationSide, resolve: NavigationLabelResolver = originalLabel): NavigationGroup[] {
  const groups = snapshot.config.groups.filter((group) => group.side === side).map(group => {
    const framework = side === 'admin' ? frameworkAdminLabel(frameworkAdminGroups, 'group', group.id, group.label, resolve) : undefined
    return {...group, label: framework ?? (group.label_source === 'default' ? resolve(group.label_descriptor, group.label) : group.label)}
  })
  if (side === 'admin' && snapshot.catalog.some((entry) => entry.id === 'menu-settings' && entry.side === side) && !groups.some((group) => group.id === 'system')) {
    return [...groups, { id: 'system', label: frameworkAdminLabel(frameworkAdminGroups, 'group', 'system', '系统配置', resolve) ?? '系统配置', side }]
  }
  return groups
}

export function defaultNavigationEntry(snapshot: NavigationSnapshot, side: NavigationSide, permissions: readonly string[]): VisibleNavigationEntry | null {
  const entries = navigationEntries(snapshot, side, permissions)
  const preferred = side === 'front' ? snapshot.config.frontDefault : snapshot.config.adminDefault
  return entries.find((entry) => entry.id === preferred) || entries.find((entry) => entry.id === (side === 'front' ? 'chat' : 'menu-settings')) || entries.find((entry) => entry.placement === 'sidebar') || null
}

export function staticFallbackNavigation(): NavigationSnapshot {
  const tenantRoles = ['tenant:manage','tenant:admin','account:manage','account:manage_tenant','group:manage','group:manage_tenant','org:manage']
  const catalog: NavigationCatalogEntry[] = [
    { id: 'chat', side: 'front', label: '对话', icon: 'message', source: 'builtin', provider_id: 'platform', ready: true, enabled: true, required_permissions: [], binding: { kind: 'builtin', target: 'chat' } },
    { id: 'board', side: 'front', label: '工作台', icon: 'grid', source: 'builtin', provider_id: 'platform', ready: true, enabled: true, required_permissions: ['task:run'], binding: { kind: 'builtin', target: 'board' } },
    { id: 'cap', side: 'front', label: '对话管理', icon: 'user', source: 'builtin', provider_id: 'platform', ready: true, enabled: true, required_permissions: [], binding: { kind: 'builtin', target: 'cap' } },
    { id: 'lib', side: 'front', label: '个人空间', icon: 'folder', source: 'builtin', provider_id: 'platform', ready: true, enabled: true, required_permissions: [], binding: { kind: 'builtin', target: 'lib' } },
    { id: 'kb', side: 'front', label: '我的记忆', icon: 'brain', source: 'builtin', provider_id: 'platform', ready: true, enabled: true, required_permissions: ['memory:read'], binding: { kind: 'builtin', target: 'kb' } },
    { id: 'settings', side: 'front', label: '设置', icon: 'gear', source: 'builtin', provider_id: 'platform', ready: true, enabled: true, required_permissions: [], binding: { kind: 'builtin', target: 'set' } },
    { id: 'tenant', side: 'admin', label: '租户与用户', icon: 'building', source: 'builtin', provider_id: 'platform', ready: true, enabled: true, required_any_permissions: tenantRoles, binding: { kind: 'builtin', target: 'tenant' } },
    { id: 'authorization', side: 'admin', label: '授权管理', icon: 'user', source: 'builtin', provider_id: 'platform', ready: true, enabled: true, required_any_permissions: [...tenantRoles, 'audit:read'], binding: { kind: 'builtin', target: 'authorization' } },
    { id: 'host', side: 'admin', label: '能力/插件治理', icon: 'layers', source: 'builtin', provider_id: 'platform', ready: true, enabled: true, required_permissions: ['tenant:admin'], binding: { kind: 'builtin', target: 'host' } },
    { id: 'pub', side: 'admin', label: '版本发布', icon: 'send', source: 'builtin', provider_id: 'platform', ready: true, enabled: true, required_permissions: ['tenant:admin'], binding: { kind: 'builtin', target: 'pub' } },
    { id: 'cfg', side: 'admin', label: '系统配置', icon: 'sliders', source: 'builtin', provider_id: 'platform', ready: true, enabled: true, required_permissions: ['tenant:admin'], binding: { kind: 'builtin', target: 'cfg' } },
    { id: 'ops', side: 'admin', label: '运营数据', icon: 'grid', source: 'builtin', provider_id: 'platform', ready: true, enabled: true, required_permissions: ['tenant:admin'], binding: { kind: 'builtin', target: 'ops' } },
    { id: 'memory', side: 'admin', label: '记忆', icon: 'brain', source: 'builtin', provider_id: 'platform', ready: true, enabled: true, required_permissions: ['tenant:admin'], binding: { kind: 'builtin', target: 'memory' } },
    { id: 'menu-settings', side: 'admin', label: '菜单与登录入口', icon: 'sliders', source: 'plugin', provider_id: 'menu-management', ready: true, enabled: true, required_permissions: ['tenant:admin'], binding: { kind: 'hosted-plugin', plugin_id: 'menu-management', view: 'admin' }, protected: true },
  ]
  const groups: NavigationGroup[] = [
    { id: 'assets', side: 'front', label: '个人资产沉淀' },
    { id: 'quick', side: 'front', label: '快捷操作' },
    { id: 'tenant', side: 'admin', label: '租户管理' },
    { id: 'plugins', side: 'admin', label: '插件管理' },
  ]
  const menus: NavigationMenuOverride[] = [
    { id: 'chat', side: 'front', group: 'quick' },
    { id: 'cap', side: 'front', group: 'assets' },
    { id: 'lib', side: 'front', group: 'assets' },
    { id: 'kb', side: 'front', group: 'assets' },
    { id: 'board', side: 'front', group: 'quick' },
    { id: 'settings', side: 'front', group: 'quick' },
    ...catalog.filter((entry) => entry.side === 'admin').map((entry) => ({ id: entry.id, side: 'admin' as const, group: ['tenant', 'authorization', 'ops', 'cfg', 'security'].includes(entry.id) ? 'tenant' : ['host', 'pub'].includes(entry.id) ? 'plugins' : 'system' })),
  ]
  menus.push({ id: 'menu-settings', side: 'admin', group: 'system', placement: 'sidebar' })
  groups.push({ id: 'system', side: 'admin', label: '系统配置' })
  return { config: { menus, groups, frontDefault: 'chat', adminDefault: 'menu-settings', showSwitch: true, rememberDays: 7, chat: {}, nav: {}, bottom: {}, list: {} }, catalog, revision: 0, catalog_revision: 'static-fallback-v1', fallback: true }
}

export function conversationCategories(list: Record<string, unknown> | undefined): ConversationCategory[] {
  const fields: [ConversationCategory, string][] = [
    ['recent', 'showRecent'], ['unfiled', 'showUngrouped'], ['archived', 'showArchived'], ['unread', 'showUnread'], ['pinned', 'showPinned'],
  ]
  const shown = fields.filter(([, key]) => list?.[key] !== false).map(([category]) => category)
  return shown.length ? shown : ['recent']
}


/** Input must be the existing permission-filtered, visible navigation entries. */
export function workspaceModeEntries(entries: VisibleNavigationEntry[], conversationLabel?: string) {
  const legal=entries.filter(entry=>entry.side==='front' && navigationRoute(entry))
  const conversation=legal.find(entry=>entry.binding.kind==='builtin' && entry.binding.target==='chat')
  return [
    ...(conversation?[{entry:conversation,label:conversationLabel ?? conversation.label,kind:'conversation' as const}]:[]),
    ...legal.filter(entry=>entry.binding.kind==='hosted-plugin' && entry.workspace_mode).map(entry=>({entry,label:entry.workspace_mode!.label,kind:'plugin' as const})),
  ]
}
export function selectWorkspaceMode(entries: VisibleNavigationEntry[], entryId: string) {
  return workspaceModeEntries(entries).find(mode=>mode.entry.id===entryId)?.entry || null
}
export function workspaceOwnsSidebar(entry: VisibleNavigationEntry | undefined) {
  return entry?.side==='front' && entry.binding.kind==='hosted-plugin' && navigationRoute(entry)!==null && entry.workspace_mode?.owns_sidebar===true
}
