import {useEffect,useSyncExternalStore} from 'react';
import {localizationHost} from './browser';
const subscribe=(listener:()=>void)=>localizationHost.client.subscribeLocale(listener);
const snapshot=()=>localizationHost.client.getTextRevision();
/** Text rendering only. State, policy writes and request ownership stay with the consumer. */
export function useLocalization(namespace:string,base:Readonly<Record<string,string>>){
 useSyncExternalStore(subscribe,snapshot,snapshot);
 return (key:string,params:Record<string,string|number>={})=>{if(!Object.prototype.hasOwnProperty.call(base,key))throw Error('unknown_ui_message_key');return localizationHost.client.t(namespace,key,params,base[key]);};
}

/** Platform modules share loading mechanics; plugin UI resources stay host-owned. */
export function usePlatformMessages(namespace:string,base:Readonly<Record<string,string>>,load:import('./dictionary.mjs').RegisterPlatformMessages){
 const text=useLocalization(namespace,base),locale=localizationHost.client.getLocale().effective_locale;
 useEffect(()=>{
  const refresh=()=>{void load(localizationHost.client,locale).catch(()=>{/* Local Chinese remains usable; next focus can retry. */})};
  const visible=()=>{if(document.visibilityState==='visible')refresh()};
  refresh();window.addEventListener('focus',refresh);document.addEventListener('visibilitychange',visible);
  return()=>{window.removeEventListener('focus',refresh);document.removeEventListener('visibilitychange',visible)};
 },[locale,load]);
 return text;
}
