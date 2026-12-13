import {usePlatformMessages} from './useLocalization'
import {CONFIG_FIELDS_BASE,registerConfigFields,resolveConfigFieldError} from './config-fields.mjs'
import {localizationHost} from './browser'
export function useConfigFieldMessages(){
 const t=usePlatformMessages('platform.config-fields',CONFIG_FIELDS_BASE,registerConfigFields)
 return {t,number:(value:number)=>localizationHost.client.formatNumber(value),resolve:(value:unknown)=>resolveConfigFieldError(localizationHost.client,value)}
}
