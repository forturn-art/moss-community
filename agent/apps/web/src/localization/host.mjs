import {createLocaleResourceLoader} from './resources.mjs';
import {registerCommon} from './common.mjs';
import {mountLocalePreferences} from './preferences.mjs';
import {createLocalizationClient} from './index.mjs';
/** Host-only factory. Session and transport never enter a plugin's UI context. */
export const LOCALIZATION_CHANGED='dsh:localization-changed';
export function createLocalizationHost({readSession,fetch:fetcher,eventTarget,document}) {
 const client=createLocalizationClient({readIdentity:()=>readSession().identity,request:async(path,options)=>{
  if(!['/localization/context','/me/locale'].includes(path))throw Error('invalid_locale_endpoint');
  const session=readSession();
  const response=await fetcher('/api/v1'+path,{...options,credentials:'same-origin',redirect:'error',cache:'no-store',
   headers:{...options.headers,...(session.token?{Authorization:'Bearer '+session.token}:{})}});
  if(!response.ok)throw Object.assign(Error('locale_request_failed'),{status:response.status});
  return response.json();
 }});
 registerCommon(client);
 const resources=createLocaleResourceLoader({client,fetch:fetcher,readIdentity:()=>readSession().identity,eventTarget,document});
 const refresh=()=>{void client.refresh().catch(()=>{/* Identity replacement/abort already invalidates the old request. */})};
 let stops=null;
 return Object.freeze({client,getNamespaceGeneration:namespace=>resources.getNamespaceGeneration(namespace),acquireResources:options=>resources.acquire(options),
  getNamespaceInstance:namespace=>resources.getNamespaceInstance(namespace),captureResourceInstances:()=>resources.captureResourceInstances(),
  start(){
   if(stops)throw Error('locale_host_already_started');
   const stopResources=resources.start();
   const apply=()=>{document.documentElement.setAttribute('lang',client.getLocale().effective_locale);document.documentElement.setAttribute('dir',client.getDirection())};
   const visible=()=>{if(document.visibilityState==='visible')refresh()};
   const storage=event=>{if(event.key===null||['dsh_token','dsh_account'].includes(event.key))refresh()};
   const unsubscribe=client.subscribeLocale(apply);apply();
   eventTarget.addEventListener('focus',refresh);eventTarget.addEventListener(LOCALIZATION_CHANGED,refresh);eventTarget.addEventListener('dsh:plugin-state-changed',refresh);eventTarget.addEventListener('storage',storage);document.addEventListener('visibilitychange',visible);
   let closed=false;
   const stop=()=>{if(closed)return;closed=true;unsubscribe();stopResources();eventTarget.removeEventListener('focus',refresh);eventTarget.removeEventListener(LOCALIZATION_CHANGED,refresh);eventTarget.removeEventListener('dsh:plugin-state-changed',refresh);eventTarget.removeEventListener('storage',storage);document.removeEventListener('visibilitychange',visible);stops=null};
   stops=stop;return stop;
  },
  capability(ensureCurrent,signal){
   const subscriptions=new Set(),mounts=new Set();
   const check=()=>{ensureCurrent();if(signal.aborted)throw new DOMException('Locale UI has unmounted','AbortError')};
   signal.addEventListener('abort',()=>{for(const handle of mounts)handle.destroy();mounts.clear();for(const close of subscriptions)close();subscriptions.clear()},{once:true});
   const sync=name=>(...args)=>{check();return client[name](...args)};
   const asyncCall=name=>async(...args)=>{check();const result=await client[name](...args);check();return result};
   const facade=Object.freeze({version:1,getLocale:sync('getLocale'),getDirection:sync('getDirection'),t:sync('t'),formatNumber:sync('formatNumber'),formatDate:sync('formatDate'),refresh:asyncCall('refresh'),readPreference:asyncCall('readPreference'),setPreference:locale=>asyncCall('setPreference')(locale,check),
    mountPreferences(container){check();const mounted=mountLocalePreferences(container,facade);let closed=false;const handle=Object.freeze({destroy(){if(closed)return;closed=true;mounted.destroy();mounts.delete(handle)}});mounts.add(handle);return handle},
    subscribeLocale(listener){check();const unsubscribe=client.subscribeLocale(()=>{try{check()}catch{return}listener()});let closed=false;const close=()=>{if(closed)return;closed=true;unsubscribe();subscriptions.delete(close)};subscriptions.add(close);return close},
   });
   return facade;
  },
 });
}
