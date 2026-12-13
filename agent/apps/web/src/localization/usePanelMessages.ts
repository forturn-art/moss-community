import {usePlatformMessages} from './useLocalization'
import {PANELS_BASE,registerPanels} from './panels.mjs'
import {localizationHost} from './browser'
import {resolveMessage} from '../../../../packages/dsh-ui/messages.mjs'
export function usePanelMessages() {
 const t=usePlatformMessages('platform.panels',PANELS_BASE,registerPanels)
 return {t,resolve:(value:unknown)=>resolveMessage(localizationHost.client,value),number:(value:number)=>localizationHost.client.formatNumber(value),state:(value?:string)=>Object.prototype.hasOwnProperty.call(PANELS_BASE,'files.state.'+value)?t('files.state.'+value):''}
}
