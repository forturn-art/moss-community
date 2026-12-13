export type Locale = 'zh-Hans'|'zh-Hant'|'en'|'es'|'fr'|'de'|'pt-BR'|'ja'|'ru'|'ar'|'ko';
export interface LocaleContext {readonly schema_version:1;readonly effective_locale:Locale;readonly default_locale:Locale;readonly available_locales:readonly Locale[];readonly preference_locale?:Locale|null;readonly revision:string;readonly status:'active'|'disabled'|'degraded';readonly fallback_reason:string|null}
export interface LocalePreference {readonly locale:Locale|null;readonly revision:string}
export interface LocaleBundle {schema_version:1;namespace:string;locale:Locale;resource_version:string;messages:Record<string,string>}
export interface LocalizationClient {
 getLocale():Readonly<LocaleContext>; getTextRevision():number;
 getAnonymousLocale():Locale|null;setAnonymousLocale(locale:Locale|null):void; getDirection():'rtl'|'ltr'; subscribeLocale(listener:()=>void):()=>void;
 refresh():Promise<Readonly<LocaleContext>>; readPreference():Promise<LocalePreference>;
 setPreference(locale:Locale|null,beforeWrite?:()=>void):Promise<{preference:LocalePreference;context:Readonly<LocaleContext>}>;
 /** Host internals only. Use the resource loader's identity-checked getter for plugin publications. */
 getNamespaceGeneration(namespace:string):string|null;
 /** Host-only current-locale availability; never exposed in plugin capability. */
 hasTranslation(namespace:string,key:string,params?:Record<string,string|number>):boolean;
 setNamespaceGeneration(namespace:string,generation:string|null):void; registerBundle(owner:string,generation:string,bundle:LocaleBundle):boolean;
 t(namespace:string,key:string,params?:Record<string,string|number>,fallback?:string):string;
 formatNumber(value:number,options?:Intl.NumberFormatOptions):string;formatDate(value:Date|number,options?:Intl.DateTimeFormatOptions):string;
 dispose():void;
}
export const SUPPORTED_LOCALES:readonly Locale[];
export function createLocalizationClient(options:{request:(path:string,options?:RequestInit)=>Promise<unknown>;readIdentity?:()=>string;onMissing?:(entry:{namespace:string;key:string;locale:Locale})=>void}):LocalizationClient;
