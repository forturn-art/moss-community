import type {LocalizationClient} from './index.mjs';
export const CONFIG_FIELDS_BASE:Readonly<Record<string,string>>;
export const registerConfigFields:import('./dictionary.mjs').RegisterPlatformMessages;
export function configFieldError(key:'error.invalid'|'error.read',params?:Record<string,string|number>,message?:string,fieldKey?:string):Error&{code:string;message_descriptor:unknown};
/** Read-only producer provenance; no payload property can manufacture a binding. */
export function getConfigFieldErrorKey(value:unknown):string|undefined;
export function resolveConfigFieldError(localization:Pick<LocalizationClient,'t'>,value:unknown,labelForKey?:(key:string)=>string):string;
