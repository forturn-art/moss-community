import {createPlatformDictionary} from './dictionary.mjs';
import {parseMessageDescriptor} from '../../../../packages/dsh-ui/messages.mjs';
export const CONFIG_FIELDS_BASE=Object.freeze({
  "summary.deep": "内容过深，请核对",
  "summary.unfilled": "（未填）",
  "summary.empty": "（空）",
  "summary.on": "开启",
  "summary.off": "关闭",
  "summary.field": "{{label}}：{{value}}",
  "summary.objectSeparator": "；",
  "summary.arraySeparator": "、",
  "entry": "条目",
  "depthExceeded": "配置层级超出支持范围",
  "error.read": "“{{label}}”配置读取失败，原输入保留，请核对。",
  "error.invalid": "请核对“{{label}}”的配置，输入已保留。",
  "action.remove": "移除",
  "action.removeItem": "移除{{label}} {{index}}",
  "action.addItem": "添加{{label}}",
  "entry.index": "{{label}} {{index}}"
});
export const registerConfigFields=createPlatformDictionary({namespace:'platform.config-fields',generation:'config-fields-v1',base:CONFIG_FIELDS_BASE,loaders:{
"zh-Hant":()=>import('./config-field-locales/zh-Hant.mjs').then(module=>module.default),
"en":()=>import('./config-field-locales/en.mjs').then(module=>module.default),
"es":()=>import('./config-field-locales/es.mjs').then(module=>module.default),
"fr":()=>import('./config-field-locales/fr.mjs').then(module=>module.default),
"de":()=>import('./config-field-locales/de.mjs').then(module=>module.default),
"pt-BR":()=>import('./config-field-locales/pt-BR.mjs').then(module=>module.default),
"ja":()=>import('./config-field-locales/ja.mjs').then(module=>module.default),
"ko":()=>import('./config-field-locales/ko.mjs').then(module=>module.default),
"ru":()=>import('./config-field-locales/ru.mjs').then(module=>module.default),
"ar":()=>import('./config-field-locales/ar.mjs').then(module=>module.default)
}});

const errorCodes={'error.invalid':'config_field_invalid','error.read':'config_field_read_failed'};
// Only the actual producer can bind a field. Payload properties, code and text
// cannot manufacture this provenance; entries expire with the Error object.
const errorFieldKeys=new WeakMap();
export function getConfigFieldErrorKey(value){return value!==null&&typeof value==='object'?errorFieldKeys.get(value):undefined;}
/** Original message/code and input remain available; localization is display-only. */
export function configFieldError(key,params={},message,fieldKey){
 if(!Object.hasOwn(errorCodes,key))throw Error('unknown_config_field_error');
 const descriptor=parseMessageDescriptor({namespace:'platform.config-fields',key,params,fallback:CONFIG_FIELDS_BASE[key]});
 if(!descriptor)throw Error('invalid_config_field_error');
 const original=message??descriptor.fallback.replace(/{{\s*(\w+)\s*}}/g,(_,name)=>String(params[name]));
 const error=Object.assign(new Error(original),{code:errorCodes[key],message_descriptor:descriptor});
 if(key==='error.invalid'&&typeof fieldKey==='string')errorFieldKeys.set(error,fieldKey);
 return error;
}
/** Unknown provider text and bad metadata stay verbatim. Call during render. */
export function resolveConfigFieldError(localization,value,labelForKey){
 const original=typeof value==='string'?value:typeof value?.message==='string'?value.message:'';
 const descriptor=parseMessageDescriptor(value?.message_descriptor,{expectedNamespace:'platform.config-fields'});
 if(!descriptor||errorCodes[descriptor.key]!==value?.code)return original;
 try{
  const fieldKey=getConfigFieldErrorKey(value);
  const label=fieldKey!==undefined&&typeof labelForKey==='function'?labelForKey(fieldKey):undefined;
  const params=typeof label==='string'?{...descriptor.params,label}:descriptor.params;
  return localization?.t?.(descriptor.namespace,descriptor.key,params,descriptor.fallback)??original;
 }catch{return original;}
}
