import {usePlatformMessages} from './useLocalization'
import {OUTPUT_BASE,registerOutput} from './output.mjs'
import {localizationHost} from './browser'

/** Presentation only. Result snapshots, evidence and business values stay raw. */
export function useOutputMessages() {
 const t=usePlatformMessages('platform.output',OUTPUT_BASE,registerOutput)
 return {
  t,
  number:(value:number)=>localizationHost.client.formatNumber(value),
  bidi:(value:string)=>'\u2068'+value+'\u2069',
  type:(value:unknown)=>{
   const key='type.'+String(value??'')
   return Object.prototype.hasOwnProperty.call(OUTPUT_BASE,key)?t(key):String(value??'')
  },
 }
}
