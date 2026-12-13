import {resolveMessage} from '../../../../packages/dsh-ui/messages.mjs'
import type {UiLocalizationSource} from '../../../../packages/dsh-ui/localization.tsx'
// A read-only relay keeps the root light. The browser host remains the only language owner.
let source:UiLocalizationSource|undefined,disconnect=()=>{},binding:symbol|undefined
const listeners=new Set<()=>void>()
const emit=()=>{for(const listener of [...listeners])try{listener()}catch{/* Isolate display listeners. */}}
export const localizationPresentation:UiLocalizationSource=Object.freeze({
  t(namespace:string,key:string,params:Record<string,string|number>={},fallback='内容暂不可用'){
    const descriptor={namespace,key,params,fallback}
    try{return resolveMessage(source,descriptor)}catch{return resolveMessage(undefined,descriptor)}
  },
  formatNumber(value:number,options?:Intl.NumberFormatOptions){
    try{const result=source?.formatNumber?.(value,options);if(typeof result==='string')return result}catch{/* Display survives provider teardown. */}
    return new Intl.NumberFormat('zh-CN',options).format(value)
  },
  subscribeLocale(listener:()=>void){listeners.add(listener);return()=>{listeners.delete(listener)}},
})
export function bindLocalizationPresentation(next:UiLocalizationSource){
  disconnect();const owner=Symbol('presentation');binding=owner;source=next
  disconnect=next.subscribeLocale(()=>{if(binding===owner)emit()});emit()
  return()=>{if(binding!==owner)return;disconnect();disconnect=()=>{};binding=undefined;source=undefined;emit()}
}
