/** Presentation only: these helpers never grant permission or change runtime mounts. */
const retiredGovernanceCategories = new Set(['系统插件', '对话插件'])
export function governanceCategoryValue(category?: string): string {
  return retiredGovernanceCategories.has(category || '') ? '' : category || ''
}
export function governanceCategoryLabel(category?: string): string {
  return governanceCategoryValue(category) || '未分类'
}
export function governanceDisplayName(values: unknown[], fallback = '未提供中文名的插件', identifier?: unknown): string {
  const chinese = values.find((value): value is string => typeof value === 'string' && /\p{Script=Han}/u.test(value))
  const id = typeof identifier === 'string' ? identifier.trim() : ''
  return chinese?.trim() || (id ? `${fallback} · ${id}` : fallback)
}
export function isFrontAsset(asset: { category?: string }) {
  const category = (asset.category || '').trim().toUpperCase()
  return !['运维工具', '运维工具组', 'FDE工具', 'FDE工具组', 'FDE组'].includes(category)
}
export function matchesAsset(asset: { name?: string; id?: string; description?: string; category?: string; tags?: string[] }, query: string) {
  const haystack = [asset.name, asset.id, asset.description, asset.category, ...(asset.tags || [])].join(' ').toLocaleLowerCase()
  return query.trim().toLocaleLowerCase().split(/\s+/).every(word => haystack.includes(word))
}
export function preferenceKey(tenant: string, account: string, name: string) {
  return `dsh:asset-ui:${encodeURIComponent(tenant)}:${encodeURIComponent(account)}:${name}`
}
export function restoreSelection(raw: string | null, available: string[]): string[] {
  if (raw === null) return available
  try { const parsed = JSON.parse(raw); return Array.isArray(parsed) ? available.filter(id => parsed.includes(id)) : available } catch { return available }
}
export function canDeleteCategory(name: string, count: number, protectedNames: string[]) {
  return !protectedNames.includes(name) && count === 0
}
export type AssetStatusFormatter = (key: string, fallback: string) => string
export function assetStatus(asset: {
  state?: string | null; kind?: string; active_version_no?: number
  entry_id?: string | null; desired_enabled?: boolean; native_state?: string | null
  instance?: { state?: string } | null; observation?: { status?: string; reason?: string }
  deployment?: { phase?: string; cleanup?: string; safe_code?: string | null }
  front_available?: boolean; hosted_plugin_id?: string | null; interface_mode?: string | null

}, format: AssetStatusFormatter = (_key, fallback) => fallback) {
  const text = (key: string, fallback: string) => format('status.' + key, fallback)
  if (asset.kind === 'capability' && asset.state === 'active') return asset.active_version_no ? text('published', '已发布') : text('pendingPublication', '待发布')
  if (asset.deployment?.cleanup === 'failed') return text('cleanupFailed', '清理失败')
  if (asset.deployment?.phase === 'failed' || asset.deployment?.safe_code) return text('deploymentFailed', '部署失败')
  if (!asset.entry_id && !asset.instance && asset.observation?.reason === 'remote_deployment') return text('remoteDeployment', '独立部署（运行未核验）')
  if (asset.kind === 'tool' && asset.front_available === true && !asset.hosted_plugin_id && !asset.interface_mode && !asset.entry_id && !asset.instance) return text('platformEntry', '平台入口')
  const nativeLabels: Record<string, [string, string]> = { PENDING: ['waitingDependencies', '等待依赖'], LOADING: ['loading', '加载中'], ACTIVE: ['loaded', '已加载'], FAILED: ['loadFailed', '加载失败'], UNLOADING: ['unloading', '卸载中'], DISPOSED: ['unloaded', '已卸载'] }
  const known = (labels: Record<string, [string, string]>, code: string) => Object.prototype.hasOwnProperty.call(labels, code) ? labels[code] : undefined
  if (asset.observation || asset.instance || asset.entry_id || asset.native_state !== undefined) {
    const observation = asset.observation?.status
    if (observation === 'fresh') {
      if (!asset.instance) return text('noInstance', '尚未创建实例')
      const label = known(nativeLabels, asset.instance.state || '')
      return label ? text(...label) : text('unknownRuntime', '运行状态未识别')
    }
    if (observation === 'no_instance') {
      return asset.entry_id && !asset.instance && asset.desired_enabled === false ? text('disabled', '已停用') : text('noInstance', '尚未创建实例')
    }
    if (observation === 'stale') return text('stale', '观测已过期')
    if (observation === 'disconnected') return text('disconnected', '实例失联')
    return text('unobserved', '尚未取得运行状态')
  }
  const labels: Record<string, [string, string]> = { ...nativeLabels, DISABLED: ['disabled', '已停用'], ERROR: ['runtimeError', '运行异常'], ready: ['running', '运行中'], active: ['available', '可用'], stopped: ['disabled', '已停用'], quarantined: ['quarantined', '已隔离'], degraded: ['runtimeError', '运行异常'], failed: ['startFailed', '启动失败'], starting: ['starting', '启动中'], offline: ['offline', '已下架'] }
  const label = known(labels, asset.state || '')
  return label ? text(...label) : asset.state || text('unmanaged', '未托管')
}
/** Badge color follows the same observed status as its text; it grants no readiness. */
export function assetStatusClass(asset: Parameters<typeof assetStatus>[0]): string {
  const status = assetStatus(asset)
  if (['部署失败', '清理失败', '加载失败', '启动失败', '已隔离'].includes(status)) return 'danger'
  if (['观测已过期', '实例失联', '尚未取得运行状态', '尚未创建实例', '运行状态未识别', '等待依赖', '加载中', '卸载中', '独立部署（运行未核验）', '运行异常'].includes(status)) return 'pending'
  if (asset.kind === 'capability' && !asset.interface_mode) return asset.state && asset.state !== 'active' ? 'danger' : (asset.active_version_no || 0) > 0 ? 'formal' : 'pending'
  return status === '运行中' && (asset.interface_mode || asset.kind === 'system' || asset.kind === 'resource') ? 'formal' : ''
}
/** Declaration qualification only; service authorization and invocation readiness remain separate. */
export function hasToolPage(frontKey?: string, frontAvailable?: boolean) {
  return frontKey === 'auto' || frontAvailable === true
}
export function assetMetaId(asset: { kind?: string; id: string; resource_id?: string }) {
  return asset.kind === 'resource' ? asset.resource_id || asset.id : asset.id
}
export function withAssetOrder<T extends { kind?: string; id: string; resource_id?: string }>(assets: T[], records: { id: string; sort_order?: number }[]): T[] {
  const order = new Map(records.map(row => [row.id, row.sort_order || 0]))
  return [...assets].sort((a, b) => (order.get(assetMetaId(a)) || 0) - (order.get(assetMetaId(b)) || 0))
}

/** Governance scope is explicit management metadata, never inferred from entry flags or names. */
export function governanceAssetScope(asset: { category?: string; governance_scope?: unknown }): 'business' | 'infrastructure' | 'unclassified' {
  if (retiredGovernanceCategories.has(asset.category || '')) return 'unclassified'
  return asset.governance_scope === 'business' || asset.governance_scope === 'infrastructure' ? asset.governance_scope : 'unclassified'
}
