import type {Locale,LocalizationClient} from './index.mjs';
export const COMMON_BASE:Readonly<Record<string,string>>;
export const LANGUAGE_NAMES:Readonly<Record<Locale,string>>;
export function registerCommon(client:LocalizationClient):void;
