import {usePlatformMessages} from './useLocalization'
import {localizationHost} from './browser'
import {SHARING_BASE,registerSharing,sharingMessage,resolveSharingMessage} from './sharing.mjs'
export function useSharingMessages(){
 const t=usePlatformMessages('platform.sharing',SHARING_BASE,registerSharing)
 return {t,message:sharingMessage,resolve:(value:unknown)=>resolveSharingMessage(localizationHost.client,value),
  timestamp:(value:string)=>{const date=Date.parse(value);return Number.isFinite(date)?localizationHost.client.formatDate(date,{dateStyle:'medium',timeStyle:'short'}):value}}
}
