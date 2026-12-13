import { HostedPluginSurface } from './hosted-plugin-surface'
import { WorkbenchView } from './tool-pages'

/** Plugin pages resolve through their approved manifest and authenticated host. */
export function ToolFrontContent({ frontKey, onBack, onNewChat, backLabel = '返回', embedded=false, onDirtyChange }: { frontKey: string; onBack: () => void; onNewChat: () => void; backLabel?: string; embedded?:boolean; onDirtyChange?:(dirty:boolean)=>void }) {
  if (frontKey === 'auto') return <WorkbenchView onBack={embedded?undefined:onBack} backLabel={backLabel} onNewChat={onNewChat}/>
  return <HostedPluginSurface pluginId={frontKey} view="front" embedded={embedded} onDirtyChange={onDirtyChange} onBack={onBack} backLabel={backLabel}/>
}
