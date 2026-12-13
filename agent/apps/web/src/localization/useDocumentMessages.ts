import {usePlatformMessages} from './useLocalization'
import {DOCUMENT_BASE,registerDocument} from './document.mjs'
import {localizationHost} from './browser'
import {resolveMessage} from '../../../../packages/dsh-ui/messages.mjs'
import {documentError} from './document-error'

export function useDocumentMessages() {
 const t=usePlatformMessages('platform.document',DOCUMENT_BASE,registerDocument)
 return {
  t,error:documentError,
  resolve:(value:unknown)=>resolveMessage(localizationHost.client,value),
  number:(value:number,options?:Intl.NumberFormatOptions)=>localizationHost.client.formatNumber(value,options),
  bidi:(value:string)=>'\u2068'+value+'\u2069',
  state:(value:string|undefined,fallback='file.state.file')=>t(Object.prototype.hasOwnProperty.call(DOCUMENT_BASE,'file.state.'+value)?'file.state.'+value:fallback),
 }
}
