import type { ProfessionalDialogueBinding } from './professional-dialogue-ui'

export type OpenHostedPluginFullViewRequest = {
  pluginId: string
  conversationId: string
  professionalProfile: ProfessionalDialogueBinding
}
type OpenHostedPluginFullViewHandler = (request: OpenHostedPluginFullViewRequest) => void | Promise<void>
let handler: OpenHostedPluginFullViewHandler | null = null

/** App-owned routing stays available before the plugin surface is loaded. */
export function registerHostedPluginFullViewHandler(next: OpenHostedPluginFullViewHandler) {
  handler = next
  return () => { if (handler === next) handler = null }
}

export async function openHostedPluginFullView(request: OpenHostedPluginFullViewRequest) {
  const current = handler
  if (!current) throw new Error('主程序尚未提供完整插件前台入口')
  await current(request)
}


/** Project only declared public location fields; opaque plugin context never enters a URL. */
export function applyHostedPluginContext(value: Record<string, unknown>, change: {
  page: (page: string | null) => void
  tool: (target: {tool: string | null; resourceId: string | null}) => void
  task: (id: string | null) => void
  workspace: boolean
  phase: (phase: 'ready' | 'unavailable') => void
  select: (id: string) => void
}) {
  if (typeof value.page === 'string' && /^[a-z][a-z0-9-]{0,63}$/.test(value.page)) change.page(value.page)
  if ('front_key' in value || Object.keys(value).length === 0) {
    const tool = typeof value.front_key === 'string' && /^[a-z0-9][a-z0-9:._-]{0,127}$/i.test(value.front_key) ? value.front_key : null
    const resourceId = tool && typeof value.tool_id === 'string' && /^[a-z0-9][a-z0-9:._-]{0,255}$/i.test(value.tool_id) ? value.tool_id : null
    change.tool({tool, resourceId})
    change.task(tool && typeof value.task_id === 'string' && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(value.task_id) ? value.task_id : null)
    if (!('page' in value)) change.page(null)
  }
  const mode = value.workspace_mode
  if (!change.workspace || !mode || typeof mode !== 'object' || Array.isArray(mode)) return
  const request = mode as {phase?: unknown; select_entry_id?: unknown}
  if (request.phase === 'ready' || request.phase === 'unavailable') change.phase(request.phase)
  if (typeof request.select_entry_id === 'string') change.select(request.select_entry_id)
}
