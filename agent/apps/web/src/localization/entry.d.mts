import type {LocalizationClient,Locale} from './index.mjs';
export const ENTRY_BASE:Readonly<Record<string,string>>;
export function registerEntry(client:LocalizationClient,locale?:Locale):Promise<void>;
