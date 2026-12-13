/**
 * 插件面板装配（maintenance S3 补齐）
 *
 * 从平台已授权插件清单读取 `hosting.surface.panels`，把每个面板注册进
 * PanelRegistry。这样插件只需声明，壳零改动即可获得新面板类型。
 *
 * 数据来源：`GET /api/v1/plugins/unified`（已按当前账号权限过滤）。
 * 壳不解析业务字段，只读 surface.panels 的结构化声明。
 */
import { registerPanel, type PanelDefinition, type PanelRefSchema, type PanelCapability } from './panel-registry.ts'
import {parseMessageDescriptor,type MessageDescriptor} from '../../../../packages/dsh-ui/messages.mjs'
import {panelFailure} from '../localization/panel-message.ts'

/** 与后端 manifest 校验一致的面板声明形状。 */
export interface DeclaredPanel {
  id: string
  type: string
  title: string
  title_descriptor?: MessageDescriptor
  icon: string
  mount: string
  ref_schema?: Record<string, unknown>
  capabilities?: string[]
}

export interface PluginAssetRow {
  id?: string
  has_ui?: boolean
  effective_enabled?: boolean
  retired?: boolean
  native_state?: string|null
  state?: string | null
}

/** 把 manifest 的 ref_schema（{key: 'string'} 形式）转成 PanelRefSchema。 */
export function normalizeRefSchema(raw: unknown): PanelRefSchema {
  const properties: PanelRefSchema['properties'] = {}
  if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
    for (const [key, value] of Object.entries(raw as Record<string, unknown>)) {
      const type = typeof value === 'string' ? value : 'string'
      if (type === 'string' || type === 'number' || type === 'integer' || type === 'boolean') {
        properties[key] = { type }
      }
    }
  }
  return { type: 'object', properties, additionalProperties: true }
}

/** 由宿主注入的挂载函数表：mount 名 → 实现。缺实现则该面板不注册并给出原因。 */
export type PanelMountTable = Record<string, (el: HTMLElement, props: unknown) => void | (() => void)>

export interface InstallResult {
  registered: string[]
  skipped: Array<{ id: string; reason: string; message_descriptor?:MessageDescriptor }>
}

/**
 * 把插件声明装配成面板。
 * 规则（与规范一致）：
 *   - 只处理 effective_enabled 且 state 非停用的插件
 *   - 缺 mount 实现、缺 ref_schema、重复 id 一律跳过并给出原因，不静默忽略
 */
export function installDeclaredPanels(
  plugins: PluginAssetRow[],
  panelsByPlugin: Record<string, DeclaredPanel[]>,
  mounts: PanelMountTable,
  register:typeof registerPanel=registerPanel,
): InstallResult {
  const registered: string[] = []
  const skipped: InstallResult['skipped'] = []
  const usable = new Set(
    plugins
      .filter(p => p.effective_enabled !== false && p.retired !== true
        && (!Object.prototype.hasOwnProperty.call(p,'native_state') || p.native_state === 'ACTIVE')
        && (!p.state || ['active','ready'].includes(String(p.state).toLowerCase())))
      .map(p => String(p.id || '')),
  )
  for (const [pluginId, panels] of Object.entries(panelsByPlugin)) {
    if (!usable.has(pluginId)) {
      for (const panel of panels) skipped.push({id:panel.id,...panelFailure(`插件 ${pluginId} 当前未启用`,'install.disabled',{id:pluginId})})
      continue
    }
    for (const panel of panels) {
      const mount = mounts[panel.mount]
      if (typeof mount !== 'function') {
        skipped.push({id:panel.id,...panelFailure(`挂载函数 ${panel.mount} 未提供`,'install.mountMissing',{name:panel.mount})})
        continue
      }
      const definition: PanelDefinition = {
        id: panel.type || panel.id,
        title: panel.title || panel.id,
        icon: panel.icon || 'file',
        source_plugin_id: pluginId,
        mount: mount as PanelDefinition['mount'],
        ref_schema: normalizeRefSchema(panel.ref_schema),
        capabilities: (Array.isArray(panel.capabilities) ? panel.capabilities : []) as PanelCapability[],
      }
      const message=parseMessageDescriptor(panel.title_descriptor,{expectedNamespace:pluginId})
      if(message&&message.fallback===panel.title)definition.title_descriptor=message
      try {
        register(definition)
        registered.push(definition.id)
      } catch (error) {
        skipped.push({id:panel.id,reason:error instanceof Error?error.message:String(error),...(error instanceof Error&&'message_descriptor' in error?{message_descriptor:error.message_descriptor as MessageDescriptor}:{})})
      }
    }
  }
  return { registered, skipped }
}

/** Provider identity is independent from the resource/tool asset UUID. */
export function declaredPanelOwner(row:Record<string,unknown>):string|null {
 for(const field of ['hosted_plugin_id','front_key','plugin_type','plugin']){
  const value=row[field];if(typeof value==='string'&&/^[a-z][a-z0-9_-]{0,63}$/.test(value))return value
 }
 return ['system','package'].includes(String(row.kind))&&typeof row.id==='string'&&/^[a-z][a-z0-9_-]{0,63}$/.test(row.id)?row.id:null
}

/**
 * 从 unified 资产行里取面板声明。
 * 后端已投影为 `surface_panels`（只含身份与引用形状，不含配置/凭据/路径）；
 * 旧的嵌套 hosting.surface 形态保留只读兼容。
 */
export function panelsOf(row: Record<string, unknown>): DeclaredPanel[] {
  const direct = Array.isArray(row.surface_panels) ? row.surface_panels : null
  const hosting = (row.hosting || {}) as Record<string, unknown>
  const surface = (hosting.surface || {}) as Record<string, unknown>
  const nested = Array.isArray(surface.panels) ? surface.panels : null
  const panels = direct ?? nested ?? []
  return panels.filter((p): p is DeclaredPanel =>
    !!p && typeof p === 'object' && typeof (p as DeclaredPanel).id === 'string')
}
