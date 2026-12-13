import { lazyPage } from './lazy-page'
const task = lazyPage(() => import('./task-workbench').then(m => ({default:m.WorkbenchView})))
export const WorkbenchView = task.Component
/** Public code only; availability still comes from the original authenticated tools endpoint. */
export function preloadToolPage(frontKey: string): Promise<unknown> {
  if (frontKey === 'auto') return task.preload()
  return Promise.resolve()
}
