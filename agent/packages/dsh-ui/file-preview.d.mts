import type {LocalizedText} from './messages.mjs';
export type {LocalizedText} from './messages.mjs';
export interface PreviewLocalization {
 t(namespace:string,key:string,params?:Record<string,string|number>,fallback?:string):string;
 subscribeLocale(listener:()=>void):()=>void;
 formatNumber?(value:number,options?:Intl.NumberFormatOptions):string;
 formatDate?(value:Date|number,options?:Intl.DateTimeFormatOptions):string;
 getLocale?():null|undefined|string|{effective_locale?:string;ui_locale?:string;direction?:string};
}
export interface PreviewValue {
 kind:string; filename?:string; representation?:LocalizedText; range?:LocalizedText;sha256?:string;text?:LocalizedText;truncated?:boolean;
 sheets?:string[];sheet?:string;page?:number;total_rows?:number;cells?:{cell:string;value:unknown}[];
 paragraphs?:{text:string}[];tables?:{index:number;rows:unknown[][]}[];paragraph_count?:number;
}
export interface PdfPreviewHandle {destroy():void}
export interface FilePreviewOptions {
 title?:LocalizedText;localization?:PreviewLocalization;embedded?:boolean;
 load(options:{sheet?:string;page?:number}):Promise<PreviewValue>;
 loadBytes(isCancelled:()=>boolean):Promise<Uint8Array>;
 download():unknown;
 pdfRenderer?(body:HTMLElement,bytes:Uint8Array,options:{signal?:AbortSignal;isCancelled:()=>boolean;localization?:PreviewLocalization}):Promise<PdfPreviewHandle>;
}
export interface FilePreviewHandle {dialog?:HTMLDialogElement;element:HTMLElement;destroy():void;ready:Promise<void>}
export function openFilePreview(container:HTMLElement,options:FilePreviewOptions):FilePreviewHandle;
