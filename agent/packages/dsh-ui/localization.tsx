import {createContext,useContext,useEffect,useMemo,useState,type ReactNode} from 'react'
import {UI_BASE_MESSAGES} from './localization-base.mjs'
import {resolveMessage,type LocalizedText} from './messages.mjs'

/** Public presentation contract only. No account, policy, transport or resource mutation. */
export interface UiLocalizationSource {
  t(namespace:string,key:string,params?:Record<string,string|number>,fallback?:string):string
  formatNumber?(value:number,options?:Intl.NumberFormatOptions):string
  subscribeLocale(listener:()=>void):()=>void
}
const TextContext=createContext<{source:UiLocalizationSource|undefined;revision:number}>({source:undefined,revision:0})
export function UiLocalizationProvider({source,children}:{source?:UiLocalizationSource;children:ReactNode}){
  const [revision,update]=useState(0)
  useEffect(()=>{
    if(!source)return
    const unsubscribe=source.subscribeLocale(()=>update(value=>value+1))
    // Catch a resource registration between first render and subscription.
    update(value=>value+1)
    return unsubscribe
  },[source])
  const value=useMemo(()=>({source,revision}),[source,revision])
  return <TextContext.Provider value={value}>{children}</TextContext.Provider>
}
export function useUiMessages(){
  const {source}=useContext(TextContext)
  return (key:string,params:Record<string,string|number>={})=>{
    if(!Object.prototype.hasOwnProperty.call(UI_BASE_MESSAGES,key))throw Error('unknown_shared_ui_message')
    const fallback=UI_BASE_MESSAGES[key]
    const descriptor={namespace:'platform.common',key,params,fallback}
    try{return resolveMessage(source,descriptor)}catch{return resolveMessage(undefined,descriptor)}
  }
}
/** Caller-owned titles, errors and descriptions retain their values until render. */
export function useUiText(){
  const {source}=useContext(TextContext)
  return (value:LocalizedText,fallback?:string)=>resolveMessage(source,value,fallback)
}

/** Read-only number display. Rounding policy stays with the caller. */
export function useUiNumberFormatter(){
  const {source}=useContext(TextContext)
  return (value:number,options?:Intl.NumberFormatOptions)=>{
    try{const result=source?.formatNumber?.(value,options);if(typeof result==='string')return result}catch{/* Display survives provider teardown. */}
    return new Intl.NumberFormat('zh-CN',options).format(value)
  }
}
