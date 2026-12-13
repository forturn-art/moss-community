import {formalConfigurationErrorReason} from '../formal-resource-configuration-policy'
import {usePlatformMessages} from './useLocalization'
import {FORMAL_CONFIG_BASE,registerFormalConfig} from './formal-config.mjs'
import {localizationHost} from './browser'
import {resolveMessage,type LocalizedText} from '../../../../packages/dsh-ui/messages.mjs'
export function useFormalConfigMessages(){
 const t=usePlatformMessages('platform.formal-config',FORMAL_CONFIG_BASE,registerFormalConfig)
 const owned=(reason?:string)=>!!reason&&Object.prototype.hasOwnProperty.call(FORMAL_CONFIG_BASE,'reason.'+reason)
 return {t,message:(key:string)=>()=>t(key),
  blocked:(value:{reason?:string;message?:string})=>owned(value.reason)?t('reason.'+value.reason):value.message,
  failure:(value:unknown)=>{
   const reason=formalConfigurationErrorReason(value)
   return owned(reason)?t('reason.'+reason):resolveMessage(localizationHost.client,value as LocalizedText)
  }}
}
