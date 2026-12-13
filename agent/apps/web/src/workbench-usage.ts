/** Public workbench purpose projection; independent of asset storage and permissions. */
export type WorkbenchUsage='direct'|'query'|'hidden'
export const WORKBENCH_USAGE_LABELS:Record<WorkbenchUsage,string>={direct:'直接操作',query:'查询与维护',hidden:'不作为独立工作台入口'}
export function readWorkbenchUsage(value:unknown):WorkbenchUsage|null {
 return value==='direct'||value==='query'||value==='hidden'?value:null
}
