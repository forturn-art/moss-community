import {LANGUAGE_NAMES} from './common.mjs';
let nextId=0;
/** The single UI control for both React hosts and non-React plugin consumers. */
export function mountLocalePreferences(container,api){
 if(!(container instanceof HTMLElement)||container.childNodes.length)throw Error('locale_container_required');
 const root=document.createElement('section'),heading=document.createElement('h3'),row=document.createElement('label'),label=document.createElement('span'),select=document.createElement('select'),hint=document.createElement('p'),notice=document.createElement('p'),retry=document.createElement('button');
 root.className='dsh-locale-preferences';root.style.cssText='display:grid;gap:8px;min-inline-size:0';heading.style.cssText='margin:8px 0;font-size:14px';row.style.cssText='display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px';
 select.dataset.localeSelect='';select.id='dsh-locale-'+(++nextId);row.htmlFor=select.id;select.style.cssText='max-inline-size:100%;min-inline-size:10rem;font:inherit;color:inherit;background:var(--card,#fff);border:1px solid var(--border,#cbd5e1);border-radius:6px;padding:7px 10px';
 hint.style.cssText=notice.style.cssText='margin:0;color:var(--ink-2,#64748b);font-size:12px;line-height:1.6;overflow-wrap:anywhere';notice.setAttribute('role','status');notice.setAttribute('aria-live','polite');retry.type='button';retry.className='btn';retry.dataset.localeRetry='';
 row.append(label,select);root.append(heading,row,hint,notice,retry);container.append(root);
 let dead=false,busy=false,draft,feedback='';
 const t=key=>api.t('platform.common','language.'+key);
 function paint(){
  if(dead)return;const state=api.getLocale(),selected=draft!==undefined?draft:(state.preference_locale||'');
  heading.textContent=t('title');label.textContent=t('display');hint.textContent=t('hint');
  const choices=[['',t('follow')],...state.available_locales.map(code=>[code,LANGUAGE_NAMES[code]])];
  if(selected&&!state.available_locales.includes(selected))choices.push([selected,LANGUAGE_NAMES[selected]]);
  const signature=JSON.stringify(choices);if(select.dataset.choices!==signature){select.replaceChildren(...choices.map(([value,text])=>{const option=document.createElement('option');option.value=value;option.textContent=text;option.disabled=Boolean(value)&&!state.available_locales.includes(value);return option}));select.dataset.choices=signature;}
  const active=state.status==='active';row.hidden=heading.hidden=hint.hidden=!active;row.style.display=active?'flex':'none';
  select.value=selected;select.disabled=busy||!active;
  const reason=!active?(state.status==='degraded'?'degraded':'off'):busy?'saving':feedback||(state.preference_locale&&!state.available_locales.includes(state.preference_locale)?'unavailable':'');
  notice.textContent=reason?t(reason):'';retry.textContent=t('retry');retry.hidden=!['failed','conflict'].includes(feedback)||busy||state.status!=='active';
  retry.style.display=retry.hidden?'none':'';
 }
 async function save(){
  if(dead||busy||draft===undefined)return;busy=true;feedback='';paint();
  try{await api.setPreference(draft||null);if(dead)return;draft=undefined;feedback='saved'}
  catch(error){if(dead)return;feedback=error?.status===409?'conflict':'failed'}
  finally{busy=false;if(!dead)paint()}
 }
 select.onchange=()=>{draft=select.value;void save()};retry.onclick=()=>void save();
 const unsubscribe=api.subscribeLocale(paint);paint();void api.refresh().catch(()=>{if(!dead){feedback='failed';paint()}});
 return Object.freeze({destroy(){if(dead)return;dead=true;unsubscribe();select.onchange=null;retry.onclick=null;root.remove()}});
}
