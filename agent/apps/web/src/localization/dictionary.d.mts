import type {Locale,LocaleBundle,LocalizationClient} from './index.mjs';
export type RegisterPlatformMessages=(client:LocalizationClient,locale?:Locale)=>Promise<void>;
export function createPlatformDictionary(options:{namespace:string;generation:string;base:Readonly<Record<string,string>>;loaders:Readonly<Partial<Record<Locale,()=>Promise<LocaleBundle>>>>}):RegisterPlatformMessages;
