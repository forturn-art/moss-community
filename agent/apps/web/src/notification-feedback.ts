/** Public, account-scoped presentation only. Never changes a message or its read state. */
import {readUiPreference, subscribeUiPreference, type UiPreferenceScope} from './ui-preferences'
import {UI_BASE_MESSAGES} from '../../../packages/dsh-ui/localization-base.mjs'
import type {UiLocalizationSource} from '../../../packages/dsh-ui/localization.tsx'

type Notice = {id:string; title:string}
const seen = new Map<string, true>()
const visible = new Map<HTMLElement, () => void>()
let localization:UiLocalizationSource|undefined
/** One tab host installs its read-only presentation source; standalone consumers keep Chinese. */
export function installNotificationLocalization(source:UiLocalizationSource){const previous=localization;localization=source;return()=>{if(localization===source)localization=previous}}

export function createNotificationFeedback(scope:UiPreferenceScope, ensureCurrent:()=>void, signal?:AbortSignal) {
  const owned=new Set<()=>void>()
  const notify=async ({id,title}:Notice):Promise<{shown:boolean;sound:'off'|'played'|'blocked'}> => {
    ensureCurrent()
    if(signal?.aborted || !scope?.id || !scope?.tenant_id || !id || typeof title!=='string')return {shown:false,sound:'off'}
    const key=JSON.stringify([scope.tenant_id,scope.id,id])
    if(seen.has(key))return {shown:false,sound:'off'}
    seen.set(key,true);if(seen.size>256)seen.delete(seen.keys().next().value!)
    if(readUiPreference(scope,'notification_popup')!=='1')return {shown:false,sound:'off'}
    const node=document.createElement('div'),copy=document.createElement('span'),close=document.createElement('button')
    node.setAttribute('role','status');node.setAttribute('aria-live','polite');node.className='notification-feedback'
    node.style.cssText='position:fixed;right:16px;bottom:16px;z-index:10000;display:flex;align-items:center;gap:16px;width:min(360px,calc(100vw - 32px));padding:14px 16px;border:1px solid var(--border);border-radius:8px;background:var(--card);color:var(--ink);box-shadow:var(--shadow-md);font-size:var(--ui-font-size,13px);overflow-wrap:anywhere'
    copy.textContent=title;close.type='button'
    node.append(copy,close)
    // One visible reminder avoids covering the application with stacked old notices.
    for(const dismiss of visible.values())dismiss()
    let timer:ReturnType<typeof setTimeout>|undefined,unsubscribe=()=>{},stopLocale=()=>{},cancelAudio=()=>{},active=true
    const dismiss=()=>{if(!active)return;active=false;cancelAudio();owned.delete(dismiss);clearTimeout(timer);unsubscribe();stopLocale();signal?.removeEventListener('abort',dismiss);visible.delete(node);node.remove()}
    const source=localization
    const localize=()=>{try{ensureCurrent()}catch{dismiss();return}const t=(key:string)=>source?.t('platform.common',key,{},UI_BASE_MESSAGES[key])??UI_BASE_MESSAGES[key];close.textContent=t('action.close');close.setAttribute('aria-label',t('notification.close'))}
    stopLocale=source?.subscribeLocale(localize)??(()=>{});localize()
    unsubscribe=subscribeUiPreference(scope,'notification_popup',value=>{if(value==='0')dismiss()})
    signal?.addEventListener('abort',dismiss,{once:true});close.onclick=dismiss
    owned.add(dismiss);visible.set(node,dismiss);document.body.append(node);timer=setTimeout(dismiss,6000)
    if(readUiPreference(scope,'notification_sound')!=='1')return {shown:true,sound:'off'}
    let audio:AudioContext|undefined
    try {
      const Audio=window.AudioContext
      if(!Audio)return {shown:true,sound:'blocked'}
      audio=new Audio();cancelAudio=()=>{void audio?.close().catch(()=>{})};
      if(audio.state==='suspended'){
        const resumed=await new Promise<boolean>(resolve=>{
          let settled=false;const finish=(ok:boolean)=>{if(settled)return;settled=true;clearTimeout(wait);resolve(ok)};
          const wait=setTimeout(()=>finish(false),800);
          cancelAudio=()=>{finish(false);void audio?.close().catch(()=>{})};
          void audio!.resume().then(()=>finish(true),()=>finish(false));
        });
        if(!resumed){if(active)cancelAudio();return {shown:active,sound:'blocked'}}
      }
      ensureCurrent()
      if(!active || signal?.aborted || audio.state!=='running' || readUiPreference(scope,'notification_popup')!=='1' || readUiPreference(scope,'notification_sound')!=='1') {void audio.close();return {shown:true,sound:'blocked'}}
      const tone=audio.createOscillator(),gain=audio.createGain();tone.frequency.value=660
      gain.gain.setValueAtTime(0.07,audio.currentTime);gain.gain.exponentialRampToValueAtTime(0.001,audio.currentTime+0.15)
      tone.connect(gain);gain.connect(audio.destination);tone.onended=()=>{void audio?.close()}
      tone.start();tone.stop(audio.currentTime+0.16)
      return {shown:true,sound:'played'}
    } catch {void audio?.close();return {shown:true,sound:'blocked'}}
  }
  return Object.assign(notify,{clear(){for(const dismiss of owned)dismiss()}})
}
