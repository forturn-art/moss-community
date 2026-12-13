/** Shared plaintext internationalization. Host-owned transport and identity only.
 * React text children / DOM textContent are the required rendering boundary.
 * Never pass these strings to innerHTML. No model, HTML or translation network.
 */
import {createInstance} from 'i18next';

export const SUPPORTED_LOCALES=Object.freeze(['zh-Hans','zh-Hant','en','es','fr','de','pt-BR','ja','ru','ar','ko']);
const supported=new Set(SUPPORTED_LOCALES),base='zh-Hans';
const namespacePattern=/^[a-z][a-z0-9_.-]{0,63}$/;
const keyPattern=/^[A-Za-z][A-Za-z0-9_.-]{0,127}$/;
const reserved=new Set(['__proto__','prototype','constructor']);
const error=code=>Object.assign(new Error(code),{code});
const plain=value=>value!==null&&typeof value==='object'&&!Array.isArray(value)&&[null,Object.prototype].includes(Object.getPrototypeOf(value));
const bounded=value=>typeof value==='string'&&value.length>0&&value.length<=256;
const fallback=()=>Object.freeze({schema_version:1,effective_locale:base,default_locale:base,available_locales:Object.freeze([base]),revision:'local-unresolved',status:'degraded',fallback_reason:'provider_unavailable'});
const freezeContext=value=>Object.freeze({...value,available_locales:Object.freeze([...value.available_locales])});
const reasons=new Set([null,'provider_absent','provider_disabled','provider_conflict','provider_unavailable','policy_invalid','preference_unavailable']);
function validateContext(value,personal) {
 const allowed=new Set(['schema_version','effective_locale','default_locale','available_locales','preference_locale','revision','status','fallback_reason']);
 if(!plain(value)||Object.keys(value).some(k=>!allowed.has(k))||value.schema_version!==1||!bounded(value.revision)
   ||!['active','disabled','degraded'].includes(value.status)||!reasons.has(value.fallback_reason)
   ||!Array.isArray(value.available_locales)||!value.available_locales.length||value.available_locales.length>11
   ||value.available_locales.some(x=>!supported.has(x))||new Set(value.available_locales).size!==value.available_locales.length
   ||!value.available_locales.includes(base)||!value.available_locales.includes(value.effective_locale)||!value.available_locales.includes(value.default_locale)
   ||(!personal&&Object.hasOwn(value,'preference_locale'))||(personal&&!Object.hasOwn(value,'preference_locale'))
   ||(Object.hasOwn(value,'preference_locale')&&value.preference_locale!==null&&!supported.has(value.preference_locale))
   ||(value.status!=='active'&&(value.available_locales.length!==1||value.effective_locale!==base||value.default_locale!==base)))throw error('invalid_locale_context');
 return freezeContext(value);
}
function validatePreference(value) {
 if(!plain(value)||Object.keys(value).sort().join(',')!=='locale,revision'||(value.locale!==null&&!supported.has(value.locale))
   ||typeof value.revision!=='string'||!/^\d{1,64}$/.test(value.revision))throw error('invalid_locale_preference');
 return Object.freeze({locale:value.locale,revision:value.revision});
}
function parameters(value) {
 if(!plain(value)||Object.keys(value).length>64)throw error('invalid_translation_params');
 const result=Object.create(null);
 for(const [key,item]of Object.entries(value)) {
  if(!/^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(key)||reserved.has(key)
    ||!(typeof item==='string'&&item.length<=8192||typeof item==='number'&&Number.isFinite(item)))throw error('invalid_translation_params');
  result[key]=item;
 }
 return result;
}
function messageParams(text) {
 if(typeof text!=='string'||!text.trim()||text.length>16384||/<\/?[A-Za-z][^>]*>|\$t\(|{{\s*-/.test(text))throw error('invalid_translation_message');
 const names=[...text.matchAll(/{{\s*([A-Za-z][A-Za-z0-9_]*)\s*}}/g)].map(match=>match[1]);
 if(text.replace(/{{\s*[A-Za-z][A-Za-z0-9_]*\s*}}/g,'').includes('{{')||names.some(name=>reserved.has(name)))throw error('invalid_translation_message');
 return [...new Set(names)].sort().join(',');
}
const pluralRoot=key=>key.replace(/_(zero|one|two|few|many|other)$/,'');

export function createLocalizationClient({request,readIdentity=()=>'',onMissing=()=>{}}={}) {
 if(typeof request!=='function'||typeof readIdentity!=='function')throw error('locale_transport_required');
 const engine=createInstance();
 void engine.init({lng:base,fallbackLng:base,supportedLngs:[...SUPPORTED_LOCALES],load:'currentOnly',initAsync:false,
   ns:[],defaultNS:false,resources:{},keySeparator:false,nsSeparator:false,returnNull:false,returnEmptyString:false,
   interpolation:{escapeValue:false,skipOnVariables:true},saveMissing:false});
 let identity=readIdentity(),epoch=0,sequence=0,dead=false,writing=false,preference=null,state=fallback(),controller=new AbortController();
 const listeners=new Set(),generations=new Map(),bundles=new Map(),baseParams=new Map(),missing=new Set();
 let textRevision=0,anonymousLocale=null,displayState=null;
 const emit=()=>{textRevision++;for(const listener of [...listeners]){try{listener();}catch{/* A consumer cannot break other subscriptions. */}}};
 function sync(notify=true) {
  if(dead)throw error('locale_client_disposed');
  const next=readIdentity();
  if(next!==identity){anonymousLocale=null;displayState=null;identity=next;epoch++;sequence++;controller.abort();controller=new AbortController();preference=null;writing=false;state=fallback();if(notify)emit();}
  return {identity,epoch};
 }
 const current=owner=>{sync();if(owner.epoch!==epoch||owner.identity!==identity)throw error('locale_identity_changed');};
 function adopt(next) {if(JSON.stringify(state)!==JSON.stringify(next)){state=next;emit();}return state;}
 async function call(path,options,owner) {
  current(owner);const value=await request(path,{...options,signal:controller.signal});current(owner);return value;
 }
 async function refresh() {
  const owner=sync(),turn=++sequence;
  try {
   const response=await call('/localization/context',{},owner);
   current(owner);
   if(turn!==sequence)return state;
   return adopt(validateContext(response,Boolean(identity)));
  }catch(cause){
   current(owner);
   if(turn===sequence)adopt(fallback());
   return state;
  }
 }
 function validateBundle(owner,generation,value) {
  if(!namespacePattern.test(owner)||reserved.has(owner))throw error('invalid_translation_namespace');
  if(!plain(value)||Object.keys(value).sort().join(',')!=='locale,messages,namespace,resource_version,schema_version'
     ||value.schema_version!==1||value.namespace!==owner)throw error('namespace_mismatch');
  if(!supported.has(value.locale)||!bounded(value.resource_version)||!plain(value.messages))throw error('invalid_translation_bundle');
  const entries=Object.entries(value.messages);
  if(!entries.length||entries.length>5000||new TextEncoder().encode(JSON.stringify(value)).length>262144)throw error('invalid_translation_bundle');
  const contracts=new Map();
  for(const [key,text]of entries) {
   if(!keyPattern.test(key)||reserved.has(key)||key.split('.').some(x=>reserved.has(x)))throw error('invalid_translation_key');
   const root=pluralRoot(key),params=messageParams(text);
   if(contracts.has(root)&&contracts.get(root)!==params)throw error('translation_params_mismatch');
   contracts.set(root,params);
  }
  if(value.locale!==base){
   const reference=baseParams.get(owner);if(!reference)throw error('base_translation_required');
   for(const [key,params]of contracts)if(!reference.has(key)||reference.get(key)!==params)throw error('translation_params_mismatch');
  }
  const key=owner+'\0'+value.locale,previous=bundles.get(key),serialized=JSON.stringify(value);
  if(previous&&previous.generation===generation&&previous.serialized!==serialized)throw error('translation_bundle_immutable');
  return {key,contracts,serialized};
 }
 const api={
  getLocale(){
   sync();
   if(identity||state.status!=='active'||!anonymousLocale||!state.available_locales.includes(anonymousLocale))return state;
   if(displayState?.source!==state||displayState.locale!==anonymousLocale)displayState={source:state,locale:anonymousLocale,value:freezeContext({...state,effective_locale:anonymousLocale})};
   return displayState.value;
  },
  getAnonymousLocale(){sync();return identity?null:anonymousLocale;},
  setAnonymousLocale(locale){
   sync();if(identity)throw error('locale_anonymous_required');
   if(locale!==null&&!supported.has(locale))throw error('unsupported_locale');
   if(locale!==null&&(state.status!=='active'||!state.available_locales.includes(locale)))throw error('locale_unavailable');
   if(anonymousLocale!==locale){anonymousLocale=locale;displayState=null;emit();}
  },
  getTextRevision(){sync();return textRevision;},
  getDirection(){return api.getLocale().effective_locale==='ar'?'rtl':'ltr';},
  subscribeLocale(listener){if(typeof listener!=='function')throw error('invalid_locale_listener');sync();listeners.add(listener);return()=>listeners.delete(listener);},
  async refresh(){await refresh();return api.getLocale();},
  async readPreference(){const owner=sync();if(!identity)throw error('locale_login_required');const response=await call('/me/locale',{},owner);current(owner);preference=validatePreference(response);return preference;},
  async setPreference(locale,beforeWrite=()=>{}){
   if(typeof beforeWrite!=='function')throw error('invalid_locale_guard');beforeWrite();
   if(locale!==null&&!supported.has(locale))throw error('unsupported_locale');
   const owner=sync();if(!identity)throw error('locale_login_required');if(writing)throw error('locale_preference_busy');writing=true;
   try {
    if(!preference)await api.readPreference();current(owner);beforeWrite();
    const response=await call('/me/locale',{method:'PATCH',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({locale,expected_revision:preference.revision})},owner);
    current(owner);const saved=validatePreference(response);
    preference=saved;await refresh();current(owner);return {preference:saved,context:state};
   }catch(cause){current(owner);if(cause?.status===409){preference=null;await refresh();current(owner);}throw cause;}finally{if(owner.epoch===epoch)writing=false;}
  },
  // Host internals only; the loader must sync its identity before consulting this.
  getNamespaceGeneration(owner){sync();return generations.get(owner)??null;},
  setNamespaceGeneration(owner,generation){
   if(!namespacePattern.test(owner)||reserved.has(owner)||generation!==null&&!bounded(generation))throw error('invalid_translation_namespace');
   if(generations.get(owner)===generation)return;
   for(const locale of SUPPORTED_LOCALES){engine.removeResourceBundle(locale,owner);bundles.delete(owner+'\0'+locale);}
   baseParams.delete(owner);generations.set(owner,generation);missing.clear();emit();
  },
  registerBundle(owner,generation,value){
   if(!bounded(generation)||generations.get(owner)!==generation)return false;
   const checked=validateBundle(owner,generation,value);
   const messages=Object.fromEntries(Object.entries(value.messages));
   engine.removeResourceBundle(value.locale,owner);engine.addResourceBundle(value.locale,owner,messages,false,true);
   bundles.set(checked.key,{generation,serialized:checked.serialized});if(value.locale===base)baseParams.set(owner,checked.contracts);
   emit();return true;
  },
  /** Host display metadata must preserve the exact original on a missing key. */
  hasTranslation(namespace,key,params={}){
   const locale=api.getLocale().effective_locale;parameters(params);
   if(!namespacePattern.test(namespace)||!keyPattern.test(key))return false;
   const messages=engine.getResourceBundle(locale,namespace);
   return Boolean(messages&&Object.hasOwn(messages,key)&&typeof messages[key]==='string');
  },
  t(namespace,key,params={},providedFallback){
   const locale=api.getLocale().effective_locale,safe=parameters(params);
   if(!namespacePattern.test(namespace)||!keyPattern.test(key))throw error('invalid_translation_key');
   const fallbackText=typeof providedFallback==='string'&&providedFallback.trim()?providedFallback:'内容暂不可用';
   const options={lng:locale,ns:namespace,defaultValue:fallbackText,replace:safe,nest:false,
     ...(typeof safe.count==='number'?{count:safe.count}:{})};
   if(!engine.exists(key,{...options,fallbackLng:false})){
    const mark=namespace+'\0'+key+'\0'+locale+'\0'+(generations.get(namespace)||'');
    if(!missing.has(mark)){if(missing.size>=1000)missing.delete(missing.values().next().value);missing.add(mark);try{onMissing({namespace,key,locale});}catch{/* Diagnostics never alter rendering. */}}
   }
   return String(engine.t(key,options));
  },
  formatNumber(value,options){return new Intl.NumberFormat(api.getLocale().effective_locale,options).format(value);},
  formatDate(value,options){return new Intl.DateTimeFormat(api.getLocale().effective_locale,options).format(value);},
  dispose(){if(dead)return;dead=true;epoch++;controller.abort();listeners.clear();preference=null;anonymousLocale=null;displayState=null;state=fallback();},
 };
 return Object.freeze(api);
}
