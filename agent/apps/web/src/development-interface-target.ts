/** Reject old destination versions that merely show a list or ignore the public target. */
export function confirmDevelopmentInterfaceTarget(handle:any,target:{id:string;revision?:string}) {
 const result=handle?.getInterfaceTargetResult?.()
 if(result?.ok!==true||result.code!=='interface_opened'||result.id!==target.id||!/^([a-f0-9]{64})$/.test(result.revision)||(target.revision!==undefined&&result.revision!==target.revision)) {
  throw Error('接口详情未打开：'+(typeof result?.code==='string'?result.code:'destination_contract_unavailable'))
 }
}
/** Late imports/readiness belong to their original surface; never clear a successor. */
export async function confirmCurrentDevelopmentInterfaceMount(handle:any,target:{id:string;revision?:string},isCurrent:()=>boolean,clear:()=>void) {
 const ensure=()=>{if(!isCurrent())throw Error('接口页面生命周期已变化。')}
 ensure();await handle?.ready;ensure()
 try {confirmDevelopmentInterfaceTarget(handle,target)}
 catch(error){if(isCurrent()){handle?.destroy?.();if(isCurrent())clear()}throw error}
}
