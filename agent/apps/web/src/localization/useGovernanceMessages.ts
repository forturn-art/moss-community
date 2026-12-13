import {usePlatformMessages} from './useLocalization'
import {GOVERNANCE_BASE,registerGovernance,governanceMessage,resolveGovernanceMessage} from './governance.mjs'
import {localizationHost} from './browser'
export function useGovernanceMessages(){
 const t=usePlatformMessages('platform.governance',GOVERNANCE_BASE,registerGovernance)
 return {t,message:governanceMessage,resolve:(value:unknown)=>resolveGovernanceMessage(localizationHost.client,value),
  number:(value:number,options?:Intl.NumberFormatOptions)=>localizationHost.client.formatNumber(value,options),
  percent:(value:number)=>localizationHost.client.formatNumber(value,{style:'percent',minimumFractionDigits:1,maximumFractionDigits:1}),
  timestamp:(value:string)=>{const time=Date.parse(value);return Number.isFinite(time)?localizationHost.client.formatDate(time,{dateStyle:'medium',timeStyle:'short'}):value}}
}
export type GovernanceMessages=ReturnType<typeof useGovernanceMessages>
