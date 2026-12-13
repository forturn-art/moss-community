export type RecoverablePlugin = {
  kind?: unknown
  interface_mode?: unknown
  state?: unknown
  status?: unknown
  entry_id?: unknown
  governance?: {standalone?: unknown}
}

/** Native entries must use Cordis preview/apply, never the legacy hosted control endpoint. */
export function isNativeLifecycleManaged(plugin: RecoverablePlugin): boolean {
  return typeof plugin.entry_id === 'string' && plugin.entry_id.length > 0
}

/** A declared independent query asset may be grouped with system plugins. */
export function hasQueryLifecycleControls(plugin: RecoverablePlugin): boolean {
  return !isNativeLifecycleManaged(plugin) && plugin.kind === 'system' && plugin.interface_mode === 'query' && plugin.governance?.standalone === true
}

/** Pure display policy; the existing authenticated enable action remains unchanged. */
export function canEnablePlugin(plugin: RecoverablePlugin, lifecycleControls: boolean, defaultEnabled: unknown = undefined): boolean {
  if (isNativeLifecycleManaged(plugin)) return false
  const existingEnable = (lifecycleControls || hasQueryLifecycleControls(plugin)) && ((!!plugin.interface_mode && ['stopped', 'failed'].includes(String(plugin.state)))
    || (!plugin.interface_mode && plugin.kind === 'tool' && plugin.status === 'disabled'))
  const stoppedSystemRecovery = plugin.kind === 'system' && !!plugin.interface_mode
    && plugin.state === 'stopped' && defaultEnabled === true
  return existingEnable || stoppedSystemRecovery
}
