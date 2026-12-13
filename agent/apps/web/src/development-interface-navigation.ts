/** Public navigation resolves IDs from the current authorized catalog, never invents them. */
export type DevelopmentInterfaceSummary = {interface:string;providerId:string;providerKind?:string;providerVersion?:string}
export type DevelopmentInterfaceTarget = {id:string;revision:string}
export function resolveDevelopmentInterface(snapshot:any, summary:DevelopmentInterfaceSummary):DevelopmentInterfaceTarget {
 if(!summary||typeof summary.interface!=='string'||!summary.interface||typeof summary.providerId!=='string'||!summary.providerId
   ||!snapshot||!/^([a-f0-9]{64})$/.test(snapshot.revision)||!Array.isArray(snapshot.records))throw Error('接口目录或目标格式无效，请刷新来源。')
 // Public SDK governance.wiring_snapshot uses platform:<descriptor.provider>.
 // Catalog's platform-sdk records preserve that same value as descriptorProvider.
 const providerMatches=(r:any)=>summary.providerKind==='platform_service'
   ? r.details?.providerId==='platform-sdk'&&typeof r.details.descriptorProvider==='string'
     &&r.details.descriptorProvider.length>0&&summary.providerId==='platform:'+r.details.descriptorProvider
   : r.details?.providerId===summary.providerId
 const matches=snapshot.records.filter((r:any)=>r?.category==='接口'&&r.details?.interface===summary.interface&&providerMatches(r))
 if(matches.length!==1||typeof matches[0].id!=='string'||!matches[0].id)throw Error('当前授权目录没有唯一匹配的接口，未打开详情。')
 const r=matches[0]
 if(summary.providerVersion&&r.details.version!==summary.providerVersion)throw Error('提供者版本已变化，请刷新治理与目录后重试。')
 return Object.freeze({id:r.id,revision:snapshot.revision})
}
export async function loadDevelopmentInterface(request:(path:string,options?:RequestInit)=>Promise<any>,summary:DevelopmentInterfaceSummary,isCurrent:()=>boolean,signal?:AbortSignal):Promise<DevelopmentInterfaceTarget> {
 const ensure=()=>{if(!isCurrent()||signal?.aborted)throw Error('账号或页面已变化，接口跳转已取消。')}
 const invoke=async(action:string)=>{ensure();const response=await request('/api/v1/hosted-plugins/development-assets/invoke',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action}),signal});ensure();if(response?.ok!==true)throw Error('开发资产目录读取失败：'+(response?.error?.code||'invalid_response'));return response.result}
 await invoke('rules_read');return resolveDevelopmentInterface(await invoke('snapshot'),summary)
}
export type DevelopmentNavigationState={identity:string;page:string;dirtyRevision:number;busy:boolean;generation:number}
/** Capture before confirmation; changing lifecycle or drafts cancels, never discards late. */
export async function runDevelopmentInterfaceNavigation({readState,confirmLeave,load,commit}: {
 readState:()=>DevelopmentNavigationState;confirmLeave:()=>Promise<boolean>;
 load:(isCurrent:()=>boolean)=>Promise<DevelopmentInterfaceTarget>;commit:(target:DevelopmentInterfaceTarget)=>void
}):Promise<boolean> {
 const owner={...readState()}
 const current=()=>{const now=readState();return !now.busy&&now.identity===owner.identity&&now.page===owner.page
   &&now.dirtyRevision===owner.dirtyRevision&&now.generation===owner.generation}
 if(owner.busy||!(await confirmLeave())||!current())return false
 const target=await load(current)
 if(!current())return false
 commit(target);return true
}
