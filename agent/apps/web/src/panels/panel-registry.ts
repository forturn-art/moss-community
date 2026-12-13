/**
 * PanelRegistry —— 右侧工作区壳的插件化注册表（maintenance S1）
 *
 * 设计约束（AGENTS §3.1 + 定稿 §2）：
 * 1. 壳只认 panelType + props + binding，不 import 任何 plugins/* 组件，不按 pluginId 分支。
 * 2. ref 由面板自己的 ref_schema 校验，壳只校验、不解释语义。
 * 3. 缺 capability / 重复 id / 缺 ref_schema 一律启动期明确失败，不静默跳过。
 */

import {parseMessageDescriptor,type MessageDescriptor} from '../../../../packages/dsh-ui/messages.mjs'
import {panelMessage,panelFailure} from '../localization/panel-message.ts'

export type PanelCapability =
  | 'plugin.invoke'
  | 'projection.read'
  | 'file.read'
  | 'file.preview'
  | 'browser.embed'
  | 'context.menu'

export interface PanelDefinition {
  /** 全局唯一 panelType，例如 'file-preview' / 'browser' / 'hosted-professional' */
  id: string
  /** 壳显示的标题（可被 tab 自身的 title 覆盖） */
  title: string
  title_descriptor?: MessageDescriptor
  /** 壳显示的图标名（沿用现有 Icon/Glyph 名称体系） */
  icon: string
  /** 归属插件 id，用于权限过滤与停用隔离；不代表壳要 import 它 */
  source_plugin_id: string
  /** 挂载函数；返回 dispose。复用现有 mount(el, props) 约定 */
  mount: PanelMount
  /** ref 的 JSON Schema 子集；壳只校验必填键与类型，不解释含义 */
  ref_schema: PanelRefSchema
  /** 需要的平台公开能力；缺失则注册失败 */
  capabilities: PanelCapability[]
}

export type PanelMount = (el: HTMLElement, props: PanelProps) => void | (() => void)

/** 最小 JSON Schema 子集：足够校验 ref 的形状，不引入第三方依赖。 */
export type PanelRefSchema = {
  type: 'object'
  properties: Record<string, { type: 'string' | 'number' | 'integer' | 'boolean'; optional?: boolean }>
  additionalProperties?: boolean
}

export interface PanelBinding {
  /** 可信会话身份，由服务端绑定生成，前端不得伪造 */
  conversation_id: string | null
  /** 业务运行标识（如 run_id），无则为 null */
  run_id: string | null
  /** 版本号，用于投影/续读与幂等 */
  version: number | null
  /** 专业对话绑定（沿用现有 ProfessionalDialogueBinding 形状） */
  professional?: unknown
}

export interface PanelProps {
  binding: PanelBinding
  /** 经 ref_schema 校验后的引用；壳不解析 */
  ref: Record<string, unknown>
  /** 现有 HostedPluginSurface 提供的运行上下文，原样透传 */
  client: unknown
  identity: unknown
  ui: unknown
  http: unknown
  files: unknown
  conversationId?: string | null
  professionalProfile?: unknown
  refreshProfessionalBinding?: () => Promise<unknown>
  onClose: () => void
  onNavigate: (target: { panelType: string; ref: Record<string, unknown> }) => void
  confirm: (options: unknown) => Promise<boolean>
  isCurrent: () => boolean
}

const registry = new Map<string, PanelDefinition>()
const listeners=new Set<()=>void>()
let revision=0
function changed(){revision++;for(const listener of listeners)listener()}
export const panelRevision=()=>revision
export function subscribePanels(listener:()=>void){listeners.add(listener);return()=>{listeners.delete(listener)}}

const ERROR_KEYS:Record<string,string>={invalid_id:'registry.invalidId',missing_title:'registry.missingTitle',invalid_title_descriptor:'registry.invalidTitleDescriptor',missing_icon:'registry.missingIcon',missing_source:'registry.missingSource',missing_mount:'registry.missingMount',missing_ref_schema:'registry.missingSchema',missing_capabilities:'registry.missingCapabilities',duplicate_id:'registry.duplicate'}

export class PanelRegistryError extends Error {
  readonly code: string
  readonly panelId: string
  readonly message_descriptor?:MessageDescriptor
  constructor(code: string, panelId: string, message: string) {
    super(message)
    this.name = 'PanelRegistryError'
    this.code = code
    this.panelId = panelId
    if(ERROR_KEYS[code])this.message_descriptor=panelMessage(ERROR_KEYS[code],{id:panelId})
  }
}

function validateDefinition(def: PanelDefinition): void {
  if (!def || typeof def.id !== 'string' || !/^[a-z][a-z0-9-]{1,63}$/.test(def.id)) {
    throw new PanelRegistryError('invalid_id', String(def?.id ?? ''), '面板类型 id 必须是小写短横线标识')
  }
  if (typeof def.title !== 'string' || !def.title.trim()) {
    throw new PanelRegistryError('missing_title', def.id, '面板缺少标题')
  }
  if(def.title_descriptor!==undefined&&!parseMessageDescriptor(def.title_descriptor)){
    throw new PanelRegistryError('invalid_title_descriptor',def.id,'面板标题描述符无效')
  }
  if (typeof def.icon !== 'string' || !def.icon.trim()) {
    throw new PanelRegistryError('missing_icon', def.id, '面板缺少图标')
  }
  if (typeof def.source_plugin_id !== 'string' || !def.source_plugin_id.trim()) {
    throw new PanelRegistryError('missing_source', def.id, '面板缺少归属插件')
  }
  if (typeof def.mount !== 'function') {
    throw new PanelRegistryError('missing_mount', def.id, '面板缺少挂载函数')
  }
  if (!def.ref_schema || def.ref_schema.type !== 'object' || typeof def.ref_schema.properties !== 'object') {
    throw new PanelRegistryError('missing_ref_schema', def.id, '面板缺少 ref_schema，壳无法校验引用')
  }
  if (!Array.isArray(def.capabilities)) {
    throw new PanelRegistryError('missing_capabilities', def.id, '面板缺少 capabilities 声明')
  }
  if (registry.has(def.id)) {
    throw new PanelRegistryError('duplicate_id', def.id, `面板类型 ${def.id} 已注册，不能重复`)
  }
}

/** 注册一个面板类型；返回注销函数。重复/非法注册立刻抛错。 */
export function registerPanel(def: PanelDefinition): () => void {
  validateDefinition(def)
  registry.set(def.id, def)
  changed()
  let released = false
  return () => {
    if (released) return
    released = true
    if (registry.get(def.id) === def) {registry.delete(def.id);changed()}
  }
}

/** 按 id 取定义；未注册返回 undefined（壳据此显示"该面板不可用"）。 */
export function getPanel(id: string): PanelDefinition | undefined {
  return registry.get(id)
}

export function listPanels(): PanelDefinition[] {
  return [...registry.values()]
}

/** 测试与热重载用；生产路径不应调用。 */
export function __resetPanels(): void {
  if(registry.size){registry.clear();changed()}
}

/** 校验 ref 是否符合面板声明的 schema；不合规返回具体缺项。 */
export function validateRef(
  def: PanelDefinition,
  ref: unknown,
): { ok: true; value: Record<string, unknown> } | { ok: false; missing: string[]; invalid: string[] } {
  const schema = def.ref_schema
  const missing: string[] = []
  const invalid: string[] = []
  if (ref === null || typeof ref !== 'object' || Array.isArray(ref)) {
    return { ok: false, missing: Object.keys(schema.properties).filter(k => !schema.properties[k].optional), invalid: ['ref'] }
  }
  const value = ref as Record<string, unknown>
  for (const [key, rule] of Object.entries(schema.properties)) {
    const has = Object.prototype.hasOwnProperty.call(value, key)
    if (!has) {
      if (!rule.optional) missing.push(key)
      continue
    }
    const actual = value[key]
    const matches =
      rule.type === 'integer'
        ? typeof actual === 'number' && Number.isInteger(actual)
        : typeof actual === rule.type
    if (!matches) invalid.push(key)
  }
  if (schema.additionalProperties === false) {
    for (const key of Object.keys(value)) {
      if (!(key in schema.properties)) invalid.push(key)
    }
  }
  return missing.length || invalid.length ? { ok: false, missing, invalid } : { ok: true, value }
}

/** 壳渲染前的统一入口：未注册或 ref 非法都给出可读原因，不静默渲染空白。 */
export function resolvePanel(panelType: string, ref: unknown):
  | { ok: true; def: PanelDefinition; ref: Record<string, unknown> }
  | { ok: false; reason: string; message_descriptor:MessageDescriptor } {
  const def = registry.get(panelType)
  if (!def) return panelFailure(`面板类型 ${panelType} 未注册`,'registry.unregistered',{id:panelType})
  const checked = validateRef(def, ref)
  if (checked.ok) return { ok: true, def, ref: checked.value }
  const parts: string[] = []
  if (checked.missing.length) parts.push(`缺少 ${checked.missing.join('、')}`)
  if (checked.invalid.length) parts.push(`类型不符 ${checked.invalid.join('、')}`)
  const reason=`面板引用无效：${parts.join('；')}`
  return checked.missing.length&&checked.invalid.length?panelFailure(reason,'registry.refBoth',{missing:checked.missing.join('、'),invalid:checked.invalid.join('、')}):panelFailure(reason,checked.missing.length?'registry.refMissing':'registry.refInvalid',{fields:(checked.missing.length?checked.missing:checked.invalid).join('、')})
}
